import zipfile
from pathlib import Path

from django import forms

from ai_integration.service import DOCX_MIME
from .models import Case, Client, Document, DocumentExtraction


class PartiesField(forms.CharField):
    """Show parties as readable lines while storing them as a JSON list."""

    def prepare_value(self, value):
        if isinstance(value, list):
            return "\n".join(value)
        return value

    def to_python(self, value):
        value = super().to_python(value)
        if not value:
            return []
        value = value.strip()
        if value.startswith("["):
            import json
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, list) and all(isinstance(item, str) for item in parsed):
                return [item.strip() for item in parsed if item.strip()]
        return [item.strip() for item in value.splitlines() if item.strip()]


class ClientForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = ["name", "contact"]
        labels = {"name": "Имя клиента или организация", "contact": "Контактные данные"}
        help_texts = {"contact": "Необязательно. Например: телефон, email или Telegram."}
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Например: ТОО «Альфа»"}),
            "contact": forms.TextInput(attrs={"placeholder": "+7 700 000 00 00 или name@example.com"}),
        }


class CaseForm(forms.ModelForm):
    class Meta:
        model = Case
        fields = ["client", "title", "description"]
        labels = {"client": "Клиент", "title": "Название дела", "description": "Краткое описание"}
        help_texts = {"description": "Необязательно. Кратко укажите задачу или предмет спора."}
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Например: Проверка договора поставки"}),
            "description": forms.Textarea(attrs={"rows": 4, "placeholder": "Что нужно проверить или решить по этому делу?"}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["client"].queryset = Client.objects.filter(owner=user)
        self.fields["client"].empty_label = "Выберите клиента"


class DocumentForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ["title", "file"]
        labels = {"title": "Название документа", "file": "Файл документа"}
        help_texts = {
            "title": "Название будет видно в списке документов.",
            "file": "Загрузите договор или его читаемый скан: PDF, Word (.docx), PNG или JPEG до 10 МБ.",
        }
        widgets = {"title": forms.TextInput(attrs={"placeholder": "Например: Договор поставки № 12"})}

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file.size > 10 * 1024 * 1024:
            raise forms.ValidationError("Максимальный размер файла — 10 МБ.")
        suffix = Path(file.name).suffix.lower()
        signatures = {".pdf": (b"%PDF-", "application/pdf"), ".png": (b"\x89PNG\r\n\x1a\n", "image/png"),
                      ".jpg": (b"\xff\xd8\xff", "image/jpeg"), ".jpeg": (b"\xff\xd8\xff", "image/jpeg"),
                      ".docx": (b"PK\x03\x04", DOCX_MIME)}
        if suffix not in signatures:
            raise forms.ValidationError("Разрешены PDF, Word (.docx), PNG и JPEG.")
        signature, mime = signatures[suffix]
        if not file.read(len(signature)).startswith(signature):
            raise forms.ValidationError("Содержимое файла не соответствует его типу.")
        file.seek(0)
        if suffix == ".docx":
            self._check_docx(file)
        self.mime_type = mime
        return file

    @staticmethod
    def _check_docx(file):
        """Файл .docx — это zip-архив. Проверяем, что внутри настоящий документ Word и он не «раздувается» при распаковке."""
        try:
            with zipfile.ZipFile(file) as archive:
                names = archive.namelist()
                unpacked_size = sum(item.file_size for item in archive.infolist())
        except (zipfile.BadZipFile, NotImplementedError):
            raise forms.ValidationError("Файл Word повреждён или не является .docx.")
        if "word/document.xml" not in names or unpacked_size > 50 * 1024 * 1024:
            raise forms.ValidationError("Содержимое файла не соответствует документу Word (.docx).")
        file.seek(0)


class DocumentTitleForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ["title"]
        labels = {"title": "Название документа"}
        widgets = {"title": forms.TextInput(attrs={"placeholder": "Например: Договор поставки № 12"})}


class ExtractionForm(forms.ModelForm):
    parties = PartiesField(
        label="Стороны документа",
        required=False,
        help_text="Укажите каждую сторону с новой строки.",
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "ТОО «Альфа»\nТОО «Бета»"}),
    )

    class Meta:
        model = DocumentExtraction
        fields = ["document_type", "parties", "document_date", "amount", "full_text"]
        labels = {
            "document_type": "Тип документа",
            "document_date": "Дата документа",
            "amount": "Сумма",
            "full_text": "Распознанный текст",
        }
        help_texts = {
            "document_date": "Проверьте дату по оригиналу.",
            "full_text": "Исправьте ошибки распознавания перед подтверждением.",
        }
        widgets = {
            "document_type": forms.TextInput(attrs={"placeholder": "Например: договор поставки"}),
            "document_date": forms.TextInput(attrs={"placeholder": "Например: 27.09.2026"}),
            "amount": forms.TextInput(attrs={"placeholder": "Например: 120 000 тенге"}),
            "full_text": forms.Textarea(attrs={"rows": 12}),
        }

class QuestionForm(forms.Form):
    text = forms.CharField(
        label="Ваш вопрос",
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Например: до какой даты нужно оплатить товар?"}),
    )

    def __init__(self, *args, disabled=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["text"].disabled = disabled
