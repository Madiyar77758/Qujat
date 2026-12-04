import io
import zipfile
from datetime import date
from unittest.mock import patch

import httpx
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from ai_integration.service import (DOCX_MIME, AIUnavailable, AnswerData, ExtractionData, _generate, answer_question,
                                    docx_to_text, extract_document)
from .models import Case, Client, Document, DocumentExtraction


class BrowserStateTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("session-owner", password="StrongPass123!")
        self.other = User.objects.create_user("session-other", password="StrongPass123!")
        client = Client.objects.create(owner=self.owner, name="Клиент сессии")
        self.case = Case.objects.create(owner=self.owner, client=client, title="Последнее дело")
        self.client.force_login(self.owner)

    def test_last_case_survives_next_request_and_cannot_cross_owners(self):
        self.client.get(reverse("case_detail", args=[self.case.pk]))
        self.assertEqual(self.client.session["last_case_id"], self.case.pk)
        response = self.client.get(reverse("session_settings"))
        self.assertEqual(response.context["last_case"], self.case)
        self.assertNotContains(response, self.client.session.session_key)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("case_detail", args=[self.case.pk])).status_code, 404)
        # Even a stale ID in the session must not reveal another owner's title.
        session = self.client.session
        session["last_case_id"] = self.case.pk
        session.save()
        response = self.client.get(reverse("session_settings"))
        self.assertIsNone(response.context["last_case"])

    def test_cookie_changes_list_on_following_request(self):
        response = self.client.post(reverse("save_browser_preferences"), {"case_view": "compact"}, secure=True)
        cookie = response.cookies["qujat_case_view"]
        self.assertEqual(cookie.value, "compact")
        self.assertEqual(cookie["max-age"], 30 * 24 * 60 * 60)
        self.assertTrue(cookie["httponly"])
        self.assertTrue(cookie["secure"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertContains(self.client.get(reverse("case_list")), "case-grid-compact")

    def test_invalid_cookie_falls_back_and_invalid_post_is_rejected(self):
        self.client.cookies["qujat_case_view"] = "invalid"
        self.assertEqual(self.client.get(reverse("case_list")).context["case_view"], "cards")
        response = self.client.post(reverse("save_browser_preferences"), {"case_view": "invalid"})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("qujat_case_view", response.cookies)

    def test_reset_preserves_authentication(self):
        self.client.get(reverse("case_detail", args=[self.case.pk]))
        response = self.client.post(reverse("save_browser_preferences"), {"action": "reset"})
        self.assertEqual(response.cookies["qujat_case_view"]["max-age"], 0)
        self.assertNotIn("last_case_id", self.client.session)
        self.assertEqual(self.client.session["_auth_user_id"], str(self.owner.pk))
        self.assertEqual(self.client.get(reverse("session_settings")).status_code, 200)

    def test_preferences_require_post_login_and_csrf(self):
        self.assertEqual(self.client.get(reverse("save_browser_preferences")).status_code, 405)
        from django.test import Client as TestClient
        protected = TestClient(enforce_csrf_checks=True)
        protected.force_login(self.owner)
        self.assertEqual(protected.post(reverse("save_browser_preferences"), {"case_view": "cards"}).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("session_settings")).status_code, 302)
        self.assertEqual(self.client.post(reverse("save_browser_preferences"), {"case_view": "cards"}).status_code, 302)


class AccessTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user("alice", password="StrongPass123!")
        self.bob = User.objects.create_user("bob", password="StrongPass123!")
        client = Client.objects.create(owner=self.alice, name="Частный клиент")
        self.case = Case.objects.create(owner=self.alice, client=client, title="Закрытое дело")

    def test_other_user_cannot_open_case_or_upload(self):
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(reverse("case_detail", args=[self.case.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("document_upload", args=[self.case.pk])).status_code, 404)

    def test_other_user_cannot_download_document(self):
        document = Document.objects.create(case=self.case, title="Договор", mime_type="application/pdf",
            file=SimpleUploadedFile("contract.pdf", b"%PDF-1.4\nTest"))
        self.addCleanup(document.file.delete, False)
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(reverse("document_download", args=[document.pk])).status_code, 404)

    def test_other_users_client_cannot_be_selected(self):
        self.client.force_login(self.bob)
        response = self.client.post(reverse("case_create"), {"client": self.case.client_id, "title": "Чужое дело"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Case.objects.filter(owner=self.bob).exists())

    def test_document_search_stays_inside_case(self):
        document = Document.objects.create(case=self.case, title="Договор", mime_type="application/pdf",
            file=SimpleUploadedFile("contract.pdf", b"%PDF-1.4\nTest"))
        self.addCleanup(document.file.delete, False)
        DocumentExtraction.objects.create(document=document, full_text="Оплата до 1 декабря")
        self.client.force_login(self.alice)
        response = self.client.get(reverse("case_detail", args=[self.case.pk]), {"q": "Оплата"})
        self.assertContains(response, "Договор")
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(reverse("case_detail", args=[self.case.pk]), {"q": "Оплата"}).status_code, 404)


class CitationTests(TestCase):
    @patch("ai_integration.service.time.sleep")
    @patch("ai_integration.service._client")
    def test_connection_failure_has_useful_message(self, get_client, sleep):
        get_client.return_value.models.generate_content.side_effect = httpx.ConnectError("offline")
        with self.assertRaisesMessage(AIUnavailable, "Нет соединения с Gemini"):
            _generate("test", AnswerData)
        self.assertEqual(get_client.return_value.models.generate_content.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    @patch("ai_integration.service._generate")
    def test_rejects_quote_not_in_source(self, generate):
        generate.return_value = (AnswerData(answer="Оплата через 10 дней", citations=[{"document_id": 1, "quote": "через 10 дней"}]), {})
        answer, citations, _ = answer_question("Когда оплата?", [{"id": 1, "title": "Договор", "text": "Оплата через 30 дней."}])
        self.assertEqual(citations, [])
        self.assertIn("Нет подтверждённого ответа", answer)

    def test_no_confirmed_documents_needs_no_api(self):
        answer, citations, raw = answer_question("Когда оплата?", [])
        self.assertEqual(citations, [])
        self.assertEqual(raw, {})


class ConfirmationTests(TestCase):
    def test_confirmed_document_creates_only_quoted_deadline(self):
        user = User.objects.create_user("lawyer", password="StrongPass123!")
        client = Client.objects.create(owner=user, name="Клиент")
        case = Case.objects.create(owner=user, client=client, title="Дело")
        document = Document.objects.create(case=case, title="Договор", mime_type="application/pdf",
            status=Document.Status.DRAFT, file=SimpleUploadedFile("test.pdf", b"%PDF-1.4\nTest"))
        self.addCleanup(document.file.delete, False)
        DocumentExtraction.objects.create(document=document, full_text="Оплата до 2026-12-01.", raw_response={
            "proposed_deadlines": [
                {"title": "Оплата", "date": "2026-12-01", "quote": "Оплата до 2026-12-01."},
                {"title": "Выдуманный срок", "date": "2026-11-01", "quote": "Не существует"},
            ]})
        self.client.force_login(user)
        response = self.client.post(reverse("document_confirm", args=[document.pk]), {
            "document_type": "Договор", "parties": '["А", "Б"]', "document_date": "", "amount": "",
            "full_text": "Оплата до 2026-12-01.",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(case.deadlines.count(), 1)
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.CONFIRMED)


class CrudTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("crud-owner", password="StrongPass123!")
        self.other = User.objects.create_user("crud-other", password="StrongPass123!")
        self.client_record = Client.objects.create(owner=self.owner, name="Клиент")
        self.case = Case.objects.create(owner=self.owner, client=self.client_record, title="Старое название")
        self.document = Document.objects.create(
            case=self.case, title="Старый документ", mime_type="application/pdf",
            file=SimpleUploadedFile("crud.pdf", b"%PDF-1.4\nTest"),
        )
        self.addCleanup(self.document.file.delete, False)

    def test_crud_pages_render_for_owner(self):
        self.client.force_login(self.owner)
        urls = [
            reverse("case_list"),
            reverse("client_update", args=[self.client_record.pk]),
            reverse("client_delete", args=[self.client_record.pk]),
            reverse("case_update", args=[self.case.pk]),
            reverse("case_delete", args=[self.case.pk]),
            reverse("document_update", args=[self.document.pk]),
            reverse("document_delete", args=[self.document.pk]),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_owner_can_update_client_case_and_document(self):
        self.client.force_login(self.owner)
        self.client.post(reverse("client_update", args=[self.client_record.pk]), {
            "name": "Новый клиент", "contact": "mail@example.com",
        })
        self.client.post(reverse("case_update", args=[self.case.pk]), {
            "client": self.client_record.pk, "title": "Новое название", "description": "Обновлено",
        })
        self.client.post(reverse("document_update", args=[self.document.pk]), {"title": "Новый документ"})
        self.client_record.refresh_from_db()
        self.case.refresh_from_db()
        self.document.refresh_from_db()
        self.assertEqual(self.client_record.name, "Новый клиент")
        self.assertEqual(self.case.title, "Новое название")
        self.assertEqual(self.document.title, "Новый документ")

    def test_owner_can_delete_full_case_then_client(self):
        self.client.force_login(self.owner)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("case_delete", args=[self.case.pk]))
        self.assertRedirects(response, reverse("case_list"))
        self.assertFalse(Case.objects.filter(pk=self.case.pk).exists())
        self.assertFalse(Document.objects.filter(pk=self.document.pk).exists())
        response = self.client.post(reverse("client_delete", args=[self.client_record.pk]))
        self.assertRedirects(response, reverse("case_list"))
        self.assertFalse(Client.objects.filter(pk=self.client_record.pk).exists())

    def test_other_user_cannot_change_or_delete_records(self):
        self.client.force_login(self.other)
        urls = [
            reverse("client_update", args=[self.client_record.pk]),
            reverse("client_delete", args=[self.client_record.pk]),
            reverse("case_update", args=[self.case.pk]),
            reverse("case_delete", args=[self.case.pk]),
            reverse("document_update", args=[self.document.pk]),
            reverse("document_delete", args=[self.document.pk]),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.post(url).status_code, 404)


class DynamicComponentsTests(TestCase):
    """ЛЗ 9: страницы подключают скрипт и содержат элементы для JavaScript-компонентов."""

    def setUp(self):
        self.owner = User.objects.create_user("js-owner", password="StrongPass123!")
        client = Client.objects.create(owner=self.owner, name="Клиент")
        self.case = Case.objects.create(owner=self.owner, client=client, title="Дело")
        self.document = Document.objects.create(
            case=self.case, title="Договор поставки", mime_type="application/pdf",
            file=SimpleUploadedFile("js.pdf", b"%PDF-1.4\nTest"),
        )
        self.addCleanup(self.document.file.delete, False)
        DocumentExtraction.objects.create(document=self.document, full_text="Текст")
        self.client.force_login(self.owner)

    def test_pages_include_script(self):
        response = self.client.get(reverse("case_list"))
        self.assertContains(response, "js/app.js")

    def test_case_page_has_filter_and_question_hooks(self):
        response = self.client.get(reverse("case_detail", args=[self.case.pk]))
        self.assertContains(response, "data-doc-filter")
        self.assertContains(response, 'data-title="договор поставки"')
        self.assertContains(response, 'data-status="uploaded"')
        self.assertContains(response, "data-question-form")

    def test_document_page_has_findings_filter_and_busy_forms(self):
        response = self.client.get(reverse("document_detail", args=[self.document.pk]))
        self.assertContains(response, "data-findings-filter")
        self.assertContains(response, "data-busy-text")


class PaginationTests(TestCase):
    """Список дел разбит на страницы по 6 дел; поиск и сортировка сохраняются в ссылках."""

    def setUp(self):
        self.owner = User.objects.create_user("page-owner", password="StrongPass123!")
        client = Client.objects.create(owner=self.owner, name="Клиент")
        for number in range(1, 14):
            Case.objects.create(owner=self.owner, client=client, title=f"Договор {number:02d}")
        self.client.force_login(self.owner)

    def test_first_page_has_six_cases(self):
        response = self.client.get(reverse("case_list"))
        self.assertEqual(len(response.context["cases"]), 6)
        self.assertContains(response, 'class="pagination"')
        self.assertContains(response, "показаны 1–6")

    def test_last_page_has_remaining_cases(self):
        response = self.client.get(reverse("case_list"), {"page": 3})
        self.assertEqual(len(response.context["cases"]), 1)
        self.assertContains(response, "показаны 13–13")

    def test_wrong_page_number_does_not_break_page(self):
        for value in ("abc", "0", "-5", "999"):
            response = self.client.get(reverse("case_list"), {"page": value})
            self.assertEqual(response.status_code, 200)

    def test_links_keep_search_and_sort(self):
        response = self.client.get(reverse("case_list"), {"q": "договор", "sort": "title"})
        self.assertContains(response, "q=%D0%B4%D0%BE%D0%B3%D0%BE%D0%B2%D0%BE%D1%80&amp;sort=title&amp;page=2")

    def test_no_pagination_for_short_list(self):
        response = self.client.get(reverse("case_list"), {"q": "Договор 01"})
        self.assertNotContains(response, 'class="pagination"')


class LayoutTests(TestCase):
    """Боковое меню показывается только вошедшему пользователю и содержит его дела."""

    def test_sidebar_for_logged_in_user_only(self):
        owner = User.objects.create_user("layout-owner", password="StrongPass123!")
        client = Client.objects.create(owner=owner, name="Клиент")
        Case.objects.create(owner=owner, client=client, title="Дело для меню")
        self.assertNotContains(self.client.get(reverse("login")), "side-nav")
        self.client.force_login(owner)
        response = self.client.get(reverse("case_list"))
        self.assertContains(response, "side-nav")
        self.assertContains(response, "Дело для меню")

    def test_sidebar_does_not_show_other_users_cases(self):
        owner = User.objects.create_user("layout-a", password="StrongPass123!")
        other = User.objects.create_user("layout-b", password="StrongPass123!")
        Case.objects.create(owner=other, client=Client.objects.create(owner=other, name="Чужой"), title="Чужое дело")
        self.client.force_login(owner)
        self.assertNotContains(self.client.get(reverse("case_list")), "Чужое дело")


class SecurityTests(TestCase):
    """Проверки защитных механизмов Django: доступ, CSRF, XSS, заголовки, cookie, ввод, файлы."""

    def setUp(self):
        self.user = User.objects.create_user("sec-user", password="StrongPass123!")
        client = Client.objects.create(owner=self.user, name="Клиент защиты")
        self.case = Case.objects.create(owner=self.user, client=client, title="<script>alert(1)</script>")
        self.client.force_login(self.user)

    def test_anonymous_user_is_sent_to_login(self):
        anonymous = self.client_class()
        for name, args in [("case_list", []), ("case_detail", [self.case.pk]), ("case_create", []),
                           ("session_settings", []), ("document_upload", [self.case.pk]), ("how_it_works", [])]:
            response = anonymous.get(reverse(name, args=args))
            self.assertEqual(response.status_code, 302, name)
            self.assertTrue(response["Location"].startswith(reverse("login")), name)

    def test_post_without_csrf_token_is_rejected(self):
        strict = self.client_class(enforce_csrf_checks=True)
        strict.force_login(self.user)
        response = strict.post(reverse("case_delete", args=[self.case.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Case.objects.filter(pk=self.case.pk).exists())

    def test_logout_needs_post(self):
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)

    def test_html_in_data_is_escaped(self):
        for url in (reverse("case_list"), reverse("case_detail", args=[self.case.pk])):
            response = self.client.get(url)
            self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
            self.assertNotContains(response, "<script>alert(1)</script>")
        response = self.client.get(reverse("case_list"), {"q": "<b>x</b>"})
        self.assertContains(response, "&lt;b&gt;x&lt;/b&gt;")
        self.assertNotContains(response, 'value="<b>x</b>"')

    def test_sql_injection_text_is_only_text(self):
        response = self.client.get(reverse("case_list"), {"q": "' OR 1=1 --"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["found"], 0)
        self.assertEqual(Case.objects.count(), 1)

    def test_security_headers(self):
        response = self.client.get(reverse("case_list"))
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["Referrer-Policy"], "same-origin")

    def test_csp_allows_scripts_only_from_own_site(self):
        policy = self.client.get(reverse("case_list"))["Content-Security-Policy"]
        directives = dict(part.strip().split(" ", 1) for part in policy.split(";") if part.strip())
        self.assertEqual(directives["script-src"], "'self'")      # без 'unsafe-inline': встроенные скрипты не запустятся
        self.assertEqual(directives["object-src"], "'none'")
        self.assertEqual(directives["frame-ancestors"], "'none'")

    def test_cookies_are_httponly_and_samesite(self):
        anonymous = self.client_class()
        page = anonymous.get(reverse("login"))
        login = anonymous.post(reverse("login"), {"username": "sec-user", "password": "StrongPass123!"})
        for response, name in ((page, "csrftoken"), (login, "sessionid")):
            cookie = response.cookies[name]
            self.assertTrue(cookie["httponly"], name)
            self.assertEqual(cookie["samesite"], "Lax", name)

    def test_bad_get_values_do_not_break_pages(self):
        bad_values = ["²", "9" * 30, "-1", "abc", "\x00", "' OR 1=1", "а" * 5000]
        for value in bad_values:
            for param in ("client", "q", "sort", "page"):
                self.assertEqual(self.client.get(reverse("case_list"), {param: value}).status_code, 200, (param, value))
            for param in ("q", "status", "sort"):
                url = reverse("case_detail", args=[self.case.pk])
                self.assertEqual(self.client.get(url, {param: value}).status_code, 200, (param, value))

    def test_upload_checks_real_content_and_type(self):
        url = reverse("document_upload", args=[self.case.pk])
        fake = {"title": "Подделка", "file": SimpleUploadedFile("fake.pdf", b"MZ-this-is-not-a-pdf")}
        script = {"title": "Скрипт", "file": SimpleUploadedFile("run.exe", b"%PDF-1.4\nTest")}
        for data in (fake, script):
            response = self.client.post(url, data)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
        self.assertFalse(Document.objects.exists())

    def test_download_is_attachment_for_owner_only(self):
        document = Document.objects.create(case=self.case, title="Договор", mime_type="application/pdf",
            file=SimpleUploadedFile("contract.pdf", b"%PDF-1.4\nTest"))
        self.addCleanup(document.file.delete, False)
        response = self.client.get(reverse("document_download", args=[document.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Disposition"].startswith("attachment"))
        response.close()
        stranger = User.objects.create_user("stranger", password="StrongPass123!")
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(reverse("document_download", args=[document.pk])).status_code, 404)


class UserScenarioTests(TestCase):
    """ЛЗ 13: основные пользовательские сценарии от начала до конца (клиент Django действует как браузер)."""

    PASSWORD = "Qwerty!Pass2026"

    def make_user(self, name="lawyer13"):
        return User.objects.create_user(name, password=self.PASSWORD)

    def upload_pdf(self, case, title="Договор поставки"):
        """Загружает PDF через форму сайта и возвращает ответ и созданный документ."""
        response = self.client.post(reverse("document_upload", args=[case.pk]), {
            "title": title, "file": SimpleUploadedFile("contract.pdf", b"%PDF-1.4\nTest")})
        document = Document.objects.get(case=case, title=title)
        self.addCleanup(document.file.delete, False)
        return response, document

    # Сценарий 1. Регистрация
    def test_signup_creates_user_and_opens_case_list(self):
        response = self.client.post(reverse("signup"), {
            "username": "newuser", "password1": self.PASSWORD, "password2": self.PASSWORD})
        self.assertRedirects(response, reverse("case_list"))
        self.assertTrue(User.objects.filter(username="newuser").exists())
        self.assertEqual(self.client.get(reverse("case_list")).status_code, 200)  # после регистрации уже вошёл

    def test_signup_rejects_weak_password(self):
        response = self.client.post(reverse("signup"), {
            "username": "weak", "password1": "12345678", "password2": "12345678"})
        self.assertEqual(response.status_code, 200)  # осталась форма с ошибками
        self.assertFalse(User.objects.filter(username="weak").exists())

    # Сценарий 2. Вход и выход
    def test_login_then_logout(self):
        self.make_user()
        response = self.client.post(reverse("login"), {"username": "lawyer13", "password": self.PASSWORD})
        self.assertRedirects(response, reverse("case_list"))
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        self.assertEqual(self.client.get(reverse("case_list")).status_code, 302)  # после выхода список закрыт

    def test_wrong_password_does_not_log_in(self):
        self.make_user()
        response = self.client.post(reverse("login"), {"username": "lawyer13", "password": "wrong-password"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    # Сценарий 3. Клиент -> дело -> документ
    def test_lawyer_creates_client_case_and_uploads_document(self):
        user = self.make_user()
        self.client.force_login(user)
        response = self.client.post(reverse("client_create"), {"name": "ООО Ромашка", "contact": "info@example.com"})
        self.assertRedirects(response, reverse("case_create"))
        customer = Client.objects.get(owner=user)
        response = self.client.post(reverse("case_create"), {
            "client": customer.pk, "title": "Спор по поставке", "description": "Задержка оплаты"})
        case = Case.objects.get(owner=user)
        self.assertRedirects(response, reverse("case_detail", args=[case.pk]))
        response, document = self.upload_pdf(case)
        self.assertRedirects(response, reverse("document_detail", args=[document.pk]))
        self.assertEqual(document.status, Document.Status.UPLOADED)
        self.assertContains(self.client.get(reverse("case_list")), "Спор по поставке")
        self.assertContains(self.client.get(reverse("case_detail", args=[case.pk])), "Договор поставки")

    # Сценарий 4. Поиск дел
    def test_search_finds_case_and_nothing_for_unknown_text(self):
        user = self.make_user()
        self.client.force_login(user)
        customer = Client.objects.create(owner=user, name="Клиент")
        Case.objects.create(owner=user, client=customer, title="Спор по поставке")
        Case.objects.create(owner=user, client=customer, title="Аренда офиса")
        found = self.client.get(reverse("case_list"), {"q": "поставке"})
        self.assertEqual(found.context["found"], 1)
        self.assertEqual([case.title for case in found.context["page_obj"]], ["Спор по поставке"])
        self.assertEqual(self.client.get(reverse("case_list"), {"q": "несуществующее"}).context["found"], 0)

    # Сценарий 5. Анализ документа -> подтверждение -> вопрос по делу (ИИ заменён заглушкой)
    @patch("cases.views.answer_question")
    @patch("cases.views.extract_document")
    def test_analyze_confirm_and_ask_question(self, extract, answer):
        user = self.make_user()
        self.client.force_login(user)
        customer = Client.objects.create(owner=user, name="Клиент")
        case = Case.objects.create(owner=user, client=customer, title="Дело")
        _, document = self.upload_pdf(case)
        text = "Оплата до 2026-12-01."
        extract.return_value = (
            ExtractionData(document_type="Договор", parties=["А", "Б"], document_date="", amount="",
                           full_text=text, deadlines=[], findings=[]),
            {"text": "{}"}, [], [{"title": "Оплата", "date": date(2026, 12, 1), "quote": text}])
        self.client.post(reverse("document_analyze", args=[document.pk]))
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.DRAFT)
        self.client.post(reverse("document_confirm", args=[document.pk]), {
            "document_type": "Договор", "parties": '["А", "Б"]', "document_date": "", "amount": "", "full_text": text})
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.CONFIRMED)
        self.assertEqual(case.deadlines.count(), 1)
        answer.return_value = ("Оплата до 1 декабря 2026 года.", [{"document_id": document.pk, "quote": text}], {})
        self.client.post(reverse("ask_question", args=[case.pk]), {"text": "Когда оплата?"})
        self.assertContains(self.client.get(reverse("case_detail", args=[case.pk])), "Оплата до 1 декабря 2026 года.")


    # Раздел «Как это работает»
    def test_how_it_works_page(self):
        self.assertEqual(self.client.get(reverse("how_it_works")).status_code, 302)  # без входа закрыт
        self.client.force_login(self.make_user())
        response = self.client.get(reverse("how_it_works"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Как это работает")
        self.assertContains(response, "Word (.docx)")
        self.assertContains(response, "Неустойка")  # пункты проверки берутся из ai_integration.CHECKLIST
        self.assertContains(self.client.get(reverse("case_list")), reverse("how_it_works"))  # ссылка в меню


def make_docx(with_text=True):
    """Собирает настоящий файл Word: абзац, таблица, абзац."""
    from docx import Document as WordDocument

    word = WordDocument()
    if with_text:
        word.add_paragraph("Договор поставки № 12")
        table = word.add_table(rows=1, cols=2)
        table.rows[0].cells[0].text = "Сторона"
        table.rows[0].cells[1].text = "ООО Ромашка"
        word.add_paragraph("Оплата до 2026-12-01.")
    buffer = io.BytesIO()
    word.save(buffer)
    return buffer.getvalue()


class WordDocumentTests(TestCase):
    """Поддержка Word (.docx): загрузка, проверка подделок, чтение текста, анализ."""

    def setUp(self):
        self.user = User.objects.create_user("word-user", password="StrongPass123!")
        customer = Client.objects.create(owner=self.user, name="Клиент")
        self.case = Case.objects.create(owner=self.user, client=customer, title="Дело")
        self.client.force_login(self.user)
        self.upload_url = reverse("document_upload", args=[self.case.pk])

    def upload_docx(self, data=None, name="contract.docx"):
        response = self.client.post(self.upload_url, {
            "title": "Договор Word", "file": SimpleUploadedFile(name, data if data is not None else make_docx())})
        document = Document.objects.filter(case=self.case).first()
        if document:
            self.addCleanup(document.file.delete, False)
        return response, document

    def test_text_keeps_paragraphs_and_tables_in_order(self):
        self.assertEqual(docx_to_text(make_docx()),
                         "Договор поставки № 12\nСторона | ООО Ромашка\nОплата до 2026-12-01.")

    def test_word_file_can_be_uploaded_and_downloaded(self):
        response, document = self.upload_docx()
        self.assertRedirects(response, reverse("document_detail", args=[document.pk]))
        self.assertEqual(document.mime_type, DOCX_MIME)
        download = self.client.get(reverse("document_download", args=[document.pk]))
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], DOCX_MIME)
        download.close()

    def test_fake_or_broken_word_files_are_rejected(self):
        not_word = io.BytesIO()
        with zipfile.ZipFile(not_word, "w") as archive:
            archive.writestr("readme.txt", "это обычный архив, а не Word")
        for data in (b"MZ-this-is-not-a-docx", b"PK\x03\x04broken", not_word.getvalue()):
            response, document = self.upload_docx(data)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
            self.assertIsNone(document)

    def test_old_word_format_is_not_allowed(self):
        response, document = self.upload_docx(b"\xd0\xcf\x11\xe0old-doc", name="old.doc")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(document)

    @patch("ai_integration.service._generate")
    def test_word_text_goes_to_ai_as_text(self, generate):
        generate.return_value = (ExtractionData(document_type="Договор", parties=[], document_date="", amount="",
                                                full_text="x", deadlines=[], findings=[]), {})
        extract_document(make_docx(), DOCX_MIME)
        sent = generate.call_args[0][0][0]
        self.assertIsInstance(sent, str)
        self.assertTrue(sent.startswith("Текст документа Word:"))
        self.assertIn("Оплата до 2026-12-01.", sent)

    def test_empty_word_file_gives_clear_message(self):
        with self.assertRaisesMessage(AIUnavailable, "нет текста"):
            extract_document(make_docx(with_text=False), DOCX_MIME)

    @patch("ai_integration.service._generate")
    def test_analysis_of_word_document_makes_draft(self, generate):
        text = "Оплата до 2026-12-01."
        generate.return_value = (ExtractionData(document_type="Договор", parties=["А", "Б"], document_date="",
                                                amount="", full_text=text, deadlines=[], findings=[]), {"text": "{}"})
        _, document = self.upload_docx()
        self.client.post(reverse("document_analyze", args=[document.pk]))
        document.refresh_from_db()
        self.assertEqual(document.status, Document.Status.DRAFT)
        self.assertEqual(document.extraction.full_text, text)


def make_pdf(text="Hello Scanner"):
    """Собирает минимальный настоящий PDF с одной страницей и (если задан) строкой текста."""
    stream = f"BT /F1 24 Tf 72 700 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)


class ScannerTests(TestCase):
    """Результат сканирования: сайт сам читает Word и PDF без ИИ и показывает текст и статистику."""

    def setUp(self):
        self.user = User.objects.create_user("scan-user", password="StrongPass123!")
        customer = Client.objects.create(owner=self.user, name="Клиент")
        self.case = Case.objects.create(owner=self.user, client=customer, title="Дело")
        self.client.force_login(self.user)

    def make_document(self, name, data, mime):
        document = Document.objects.create(case=self.case, title="Образец", mime_type=mime,
                                           file=SimpleUploadedFile(name, data))
        self.addCleanup(document.file.delete, False)
        return document

    def scan(self, document):
        return self.client.get(reverse("document_scan", args=[document.pk]))

    def test_word_scan_shows_text_and_counts(self):
        response = self.scan(self.make_document("a.docx", make_docx(), DOCX_MIME))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Договор поставки № 12")
        self.assertContains(response, "Оплата до 2026-12-01.")
        self.assertContains(response, "Таблиц: <strong>1</strong>")
        self.assertContains(response, "Абзацев: <strong>2</strong>")

    def test_pdf_scan_shows_text_by_page(self):
        response = self.scan(self.make_document("a.pdf", make_pdf("Hello Scanner"), "application/pdf"))
        self.assertContains(response, "Страница 1")
        self.assertContains(response, "Hello Scanner")
        self.assertContains(response, "Страниц: <strong>1</strong>")

    def test_pdf_without_text_layer_is_explained(self):
        response = self.scan(self.make_document("a.pdf", make_pdf(""), "application/pdf"))
        self.assertContains(response, "нет текстового слоя")
        self.assertContains(response, "На этой странице нет текста.")

    def test_broken_files_show_message_not_error(self):
        for name, data, mime in (("a.pdf", b"%PDF-1.4 broken", "application/pdf"), ("a.docx", b"PK\x03\x04broken", DOCX_MIME)):
            response = self.scan(self.make_document(name, data, mime))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Не удалось прочитать")

    def test_photo_is_explained(self):
        response = self.scan(self.make_document("a.png", b"\x89PNG\r\n\x1a\nxx", "image/png"))
        self.assertContains(response, "Текст на фото сайт сам не читает")

    def test_text_from_file_is_escaped(self):
        from docx import Document as WordDocument

        word, buffer = WordDocument(), io.BytesIO()
        word.add_paragraph("<script>alert(1)</script>")
        word.save(buffer)
        response = self.scan(self.make_document("x.docx", buffer.getvalue(), DOCX_MIME))
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotContains(response, "<script>alert(1)</script>")

    def test_scan_is_for_owner_only(self):
        document = self.make_document("a.docx", make_docx(), DOCX_MIME)
        self.client.force_login(User.objects.create_user("stranger-scan", password="StrongPass123!"))
        self.assertEqual(self.scan(document).status_code, 404)
        self.client.logout()
        response = self.scan(document)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("login")))

    def test_button_is_on_document_page(self):
        document = self.make_document("a.docx", make_docx(), DOCX_MIME)
        page = self.client.get(reverse("document_detail", args=[document.pk]))
        self.assertContains(page, reverse("document_scan", args=[document.pk]))
        self.assertContains(page, "Результат сканирования")
