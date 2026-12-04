from django.conf import settings
from django.db import models


class Client(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="clients")
    name = models.CharField(max_length=200)
    contact = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Case(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cases")
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="cases")
    title = models.CharField(max_length=250)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class Document(models.Model):
    class Status(models.TextChoices):
        UPLOADED = "uploaded", "Загружен"
        DRAFT = "draft", "Черновик ИИ"
        CONFIRMED = "confirmed", "Подтверждён"
        ERROR = "error", "Ошибка анализа"

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="documents")
    title = models.CharField(max_length=250)
    file = models.FileField(upload_to="documents/%Y/%m/")
    mime_type = models.CharField(max_length=100)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.UPLOADED)
    error_message = models.TextField(blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class DocumentExtraction(models.Model):
    document = models.OneToOneField(Document, on_delete=models.CASCADE, related_name="extraction")
    document_type = models.CharField(max_length=100, blank=True)
    parties = models.JSONField(default=list)
    document_date = models.CharField(max_length=40, blank=True)
    amount = models.CharField(max_length=100, blank=True)
    full_text = models.TextField(blank=True)
    raw_response = models.JSONField(default=dict)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)


class ChecklistFinding(models.Model):
    extraction = models.ForeignKey(DocumentExtraction, on_delete=models.CASCADE, related_name="findings")
    item = models.CharField(max_length=80)
    severity = models.CharField(max_length=16)
    quote = models.TextField(blank=True)
    suggestion = models.TextField(blank=True)


class Deadline(models.Model):
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="deadlines")
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="deadlines")
    title = models.CharField(max_length=250)
    due_date = models.DateField()
    quote = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)


class Question(models.Model):
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="questions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    text = models.TextField()
    answer = models.TextField()
    citations = models.JSONField(default=list)
    raw_response = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
