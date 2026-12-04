import os

from django.core.management.base import BaseCommand, CommandError

from ai_integration.service import AnswerData, _generate


class Command(BaseCommand):
    help = "Проверить подключение к Gemini коротким запросом без пользовательских документов"

    def add_arguments(self, parser):
        parser.add_argument("--model", help="Проверить другую модель, не меняя .env")

    def handle(self, *args, **options):
        if not os.getenv("GEMINI_API_KEY"):
            raise CommandError("В .env не задан GEMINI_API_KEY.")
        if options["model"]:
            os.environ["GEMINI_MODEL"] = options["model"]
        try:
            result, raw = _generate(
                "Верни JSON: answer должен быть словом 'готово', citations — пустым списком.", AnswerData
            )
        except Exception as exc:
            code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
            detail = f", код {code}" if code else ""
            raise CommandError(f"Gemini недоступен: {type(exc).__name__}{detail}.") from None
        if not result.answer:
            raise CommandError("Gemini вернул пустой ответ.")
        self.stdout.write(self.style.SUCCESS(f"Gemini подключён. Модель: {raw['model']}"))
