import os
import logging

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import transaction
from django.db import connection
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils import timezone
from django.views.decorators.http import require_POST

from ai_integration.service import CHECKLIST, AIUnavailable, answer_question, extract_document
from .forms import CaseForm, ClientForm, DocumentForm, DocumentTitleForm, ExtractionForm, QuestionForm
from .scanner import scan_file
from .models import Case, ChecklistFinding, Client, Deadline, Document, DocumentExtraction, Question

logger = logging.getLogger(__name__)


@login_required
def session_settings(request):
    # Читаем ID сессии, последнее дело и cookie вида списка.
    session_id = request.session.session_key or ""
    saved_view = request.COOKIES.get("qujat_case_view")
    last_case = Case.objects.filter(owner=request.user, pk=request.session.get("last_case_id")).first()
    return render(request, "cases/session_settings.html", {
        "session_id_preview": session_id[:6] + "…" + session_id[-4:] if session_id else "Нет",
        "last_case": last_case,
        "case_view": "compact" if request.COOKIES.get("qujat_case_view") == "compact" else "cards",
        "saved_view_cookie": saved_view if saved_view in {"cards", "compact"} else "",
    })


def _delete_stored_files(files):
    for storage, name in files:
        storage.delete(name)


def signup(request):
    if request.user.is_authenticated:
        return redirect("case_list")
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("case_list")
    return render(request, "registration/signup.html", {"form": form})


@login_required
def how_it_works(request):
    """Раздел «Как это работает»: порядок обработки документа по шагам."""
    return render(request, "cases/how_it_works.html", {"checklist": list(CHECKLIST.values())})


CASE_SORTS = {
    "new": "Сначала новые",
    "old": "Сначала старые",
    "title": "По названию (А–Я)",
    "docs": "По числу документов",
}
CASES_PER_PAGE = 6
DOCUMENT_SORTS = {
    "new": "Сначала новые",
    "old": "Сначала старые",
    "title": "По названию (А–Я)",
}


def _clean_query(value):
    """Строка поиска из GET: без символа NUL (PostgreSQL его не принимает), не длиннее 200 знаков."""
    return value.replace("\x00", "").strip()[:200]


def _int_param(value):
    """Число из GET: только цифры 0-9 и не длиннее 9 знаков, иначе None (так нет ошибки 500)."""
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 9 else None


def _search_q(needle, *fields):
    """Поиск icontains сразу по нескольким полям (Q с «или»), выполняется в базе данных.

    SQLite не различает регистр кириллицы в LIKE, поэтому добавляем несколько вариантов написания.
    """
    variants = {needle, needle.lower(), needle.upper(), needle.capitalize(), needle.title()}
    query = Q()
    for field in fields:
        for variant in variants:
            query |= Q(**{f"{field}__icontains": variant})
    return query


def _decorate_deadlines(deadlines, today):
    """Добавляет к срокам число дней до даты и уровень срочности для цветной метки."""
    result = []
    for deadline in deadlines:
        days = (deadline.due_date - today).days
        if days < 0:
            level, label = "overdue", f"просрочен на {-days} дн."
        elif days == 0:
            level, label = "urgent", "сегодня"
        elif days == 1:
            level, label = "urgent", "завтра"
        elif days <= 3:
            level, label = "urgent", f"через {days} дн."
        elif days <= 14:
            level, label = "soon", f"через {days} дн."
        else:
            level, label = "later", f"через {days} дн."
        deadline.days_left, deadline.level, deadline.label = days, level, label
        result.append(deadline)
    return result


@login_required
def case_list(request):
    all_cases = Case.objects.filter(owner=request.user).select_related("client").annotate(
        document_count=Count("documents"),
        confirmed_count=Count("documents", filter=Q(documents__status=Document.Status.CONFIRMED)),
    )
    clients = Client.objects.filter(owner=request.user).annotate(case_count=Count("cases")).order_by("name")

    # Параметры поиска, фильтра и сортировки приходят в строке запроса (GET).
    search = _clean_query(request.GET.get("q", ""))
    selected_client = _int_param(request.GET.get("client", ""))
    sort = request.GET.get("sort", "new")
    if sort not in CASE_SORTS:
        sort = "new"

    # Условия добавляются к QuerySet по одному, в базу уходит один запрос (отложенное выполнение).
    cases = all_cases
    if selected_client:
        cases = cases.filter(client_id=selected_client)
    if search:
        cases = cases.filter(_search_q(search, "title", "client__name", "description"))
    # Последний ключ (pk) делает порядок стабильным: записи не «прыгают» между страницами.
    ordering = {"new": ("-created_at", "-pk"), "old": ("created_at", "pk"), "title": ("title", "pk"),
                "docs": ("-document_count", "-created_at", "-pk")}
    cases = cases.order_by(*ordering[sort])

    # Пагинация: показываем CASES_PER_PAGE дел на странице. Неверный номер страницы Django заменяет на ближайший.
    paginator = Paginator(cases, CASES_PER_PAGE)
    page_obj = paginator.get_page(request.GET.get("page"))
    page_numbers = paginator.get_elided_page_range(page_obj.number, on_each_side=1, on_ends=1)
    # Ссылки на другие страницы сохраняют поиск, фильтр и сортировку.
    link_params = {"q": search, "client": selected_client or "", "sort": sort if sort != "new" else ""}
    query_string = urlencode({k: v for k, v in link_params.items() if v})

    case_view = request.COOKIES.get("qujat_case_view", "cards")
    if case_view not in {"cards", "compact"}:
        case_view = "cards"
    last_case = Case.objects.filter(owner=request.user, pk=request.session.get("last_case_id")).first()

    # Сводка и ближайшие сроки по всем делам пользователя.
    today = timezone.localdate()
    user_deadlines = Deadline.objects.filter(case__owner=request.user).select_related("case", "document").order_by("due_date")
    decorated = _decorate_deadlines(user_deadlines, today)
    overdue = [d for d in decorated if d.days_left < 0][-2:]
    upcoming = (overdue + [d for d in decorated if d.days_left >= 0])[:4]
    next_by_case = {}  # срок, который показываем на карточке дела
    for deadline in decorated:
        # Самый ранний срок дела: просроченный показываем первым, он важнее всего.
        next_by_case.setdefault(deadline.case_id, deadline)
    for case in page_obj:
        case.next_deadline = next_by_case.get(case.pk)
    stats = {
        "documents": Document.objects.filter(case__owner=request.user).count(),
        "confirmed": Document.objects.filter(case__owner=request.user, status=Document.Status.CONFIRMED).count(),
        "soon": sum(1 for d in decorated if 0 <= d.days_left <= 14),
        "overdue": sum(1 for d in decorated if d.days_left < 0),
    }
    return render(request, "cases/case_list.html", {
        "stats": stats, "upcoming": upcoming,
        "cases": page_obj, "page_obj": page_obj, "page_numbers": page_numbers, "ellipsis": paginator.ELLIPSIS,
        "query_string": query_string, "clients": clients, "gemini_ready": bool(os.getenv("GEMINI_API_KEY")),
        "case_view": case_view, "last_case": last_case,
        "search": search, "selected_client": selected_client, "sort": sort, "sort_choices": CASE_SORTS.items(),
        "total_cases": all_cases.count(), "found": paginator.count,
        "is_filtered": bool(search or selected_client),
    })


@login_required
@require_POST
def save_browser_preferences(request):
    action = request.POST.get("action", "save")
    if action == "reset":
        # Delete only our preference; keep the authenticated session alive.
        request.session.pop("last_case_id", None)
        response = redirect("session_settings")
        response.delete_cookie("qujat_case_view", path="/", samesite="Lax")
        messages.success(request, "Настройки браузера и последнее дело сброшены.")
        return response
    case_view = request.POST.get("case_view")
    if action != "save" or case_view not in {"cards", "compact"}:
        return HttpResponseBadRequest("Недопустимый вид списка.")
    response = redirect("session_settings")
    response.set_cookie("qujat_case_view", case_view, max_age=30 * 24 * 60 * 60,
                        httponly=True, secure=request.is_secure(), samesite="Lax", path="/")
    messages.success(request, "Вид списка сохранён в cookie на 30 дней.")
    return response


@login_required
def client_create(request):
    form = ClientForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        client = form.save(commit=False)
        client.owner = request.user
        client.save()
        messages.success(request, "Клиент создан.")
        return redirect("case_create")
    return render(request, "cases/form.html", {"form": form, "heading": "Новый клиент", "submit": "Создать клиента"})


@login_required
def client_update(request, pk):
    client = get_object_or_404(Client, pk=pk, owner=request.user)
    form = ClientForm(request.POST or None, instance=client)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Данные клиента обновлены.")
        return redirect("case_list")
    return render(request, "cases/form.html", {
        "form": form, "heading": "Редактировать клиента", "submit": "Сохранить изменения",
        "back_url": reverse("case_list"),
    })


@login_required
def client_delete(request, pk):
    client = get_object_or_404(Client.objects.annotate(case_count=Count("cases")), pk=pk, owner=request.user)
    if request.method == "POST":
        if client.case_count:
            messages.error(request, "Клиента нельзя удалить, пока у него есть дела. Сначала удалите его дела.")
        else:
            client.delete()
            messages.success(request, "Клиент удалён.")
        return redirect("case_list")
    return render(request, "cases/confirm_delete.html", {
        "heading": "Удалить клиента?", "object_name": client.name,
        "warning": ("У клиента есть дела, поэтому удаление сейчас недоступно. Сначала удалите связанные дела."
                    if client.case_count else "Контактные данные клиента будут удалены без возможности восстановления."),
        "can_delete": not client.case_count, "cancel_url": reverse("case_list"),
    })


@login_required
def case_create(request):
    form = CaseForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        case = form.save(commit=False)
        case.owner = request.user
        case.save()
        return redirect("case_detail", pk=case.pk)
    return render(request, "cases/form.html", {"form": form, "heading": "Новое дело", "submit": "Создать дело",
                                               "note": "Сначала создайте клиента, если его ещё нет."})


@login_required
def case_update(request, pk):
    case = get_object_or_404(Case, pk=pk, owner=request.user)
    form = CaseForm(request.POST or None, instance=case, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Дело обновлено.")
        return redirect("case_detail", pk=case.pk)
    return render(request, "cases/form.html", {
        "form": form, "heading": "Редактировать дело", "submit": "Сохранить изменения",
        "back_url": reverse("case_detail", args=[case.pk]),
    })


@login_required
def case_delete(request, pk):
    case = get_object_or_404(Case.objects.select_related("client"), pk=pk, owner=request.user)
    if request.method == "POST":
        files = [(document.file.storage, document.file.name) for document in case.documents.all() if document.file]
        with transaction.atomic():
            case.delete()
            transaction.on_commit(lambda files=files: _delete_stored_files(files))
        messages.success(request, "Дело и связанные с ним данные удалены.")
        return redirect("case_list")
    return render(request, "cases/confirm_delete.html", {
        "heading": "Удалить дело?", "object_name": case.title,
        "warning": "Будут удалены документы, результаты анализа, сроки и история вопросов этого дела.",
        "can_delete": True, "cancel_url": reverse("case_detail", args=[case.pk]),
    })


@login_required
def case_detail(request, pk):
    case = get_object_or_404(Case.objects.select_related("client"), pk=pk, owner=request.user)
    # Store only an ID; recheck ownership whenever it is read.
    request.session["last_case_id"] = case.pk
    search = _clean_query(request.GET.get("q", ""))
    status = request.GET.get("status", "")
    if status not in Document.Status.values:
        status = ""
    sort = request.GET.get("sort", "new")
    if sort not in DOCUMENT_SORTS:
        sort = "new"

    documents = case.documents.all()
    if status:
        documents = documents.filter(status=status)
    documents = documents.order_by("uploaded_at", "pk") if sort == "old" else documents.order_by("-uploaded_at", "-pk")
    postgres = connection.vendor == "postgresql"
    if search and postgres:
        from django.contrib.postgres.search import SearchQuery, SearchVector
        documents = documents.annotate(search_text=SearchVector("title", "extraction__full_text", config="simple"))
        documents = documents.filter(search_text=SearchQuery(search, config="simple"))
    if search and not postgres:
        documents = documents.filter(_search_q(search, "title", "extraction__full_text"))
    if sort == "title":
        documents = documents.order_by("title", "pk")

    has_confirmed_documents = case.documents.filter(
        status=Document.Status.CONFIRMED, extraction__full_text__gt=""
    ).exists()
    total_documents = case.documents.count()
    questions = case.questions.order_by("-created_at")[:20]
    # Какие шаги работы по делу уже выполнены (для подсветки в списке шагов).
    steps_done = [
        total_documents > 0,
        case.documents.filter(status__in=[Document.Status.DRAFT, Document.Status.CONFIRMED]).exists(),
        has_confirmed_documents,
        case.questions.exists(),
    ]
    return render(request, "cases/case_detail.html", {
        "steps_done": steps_done,
        "confirmed_documents": case.documents.filter(status=Document.Status.CONFIRMED).count(),
        "case": case, "documents": documents, "search": search,
        "status": status, "status_choices": Document.Status.choices,
        "sort": sort, "sort_choices": DOCUMENT_SORTS.items(),
        "total_documents": total_documents,
        "is_filtered": bool(search or status),
        "gemini_ready": bool(os.getenv("GEMINI_API_KEY")),
        "deadlines": _decorate_deadlines(case.deadlines.select_related("document").order_by("due_date"), timezone.localdate()),
        "has_confirmed_documents": has_confirmed_documents,
        "questions": questions,
        "question_form": QuestionForm(disabled=not has_confirmed_documents),
    })


@login_required
def document_upload(request, case_pk):
    case = get_object_or_404(Case, pk=case_pk, owner=request.user)
    form = DocumentForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        document = form.save(commit=False)
        document.case = case
        document.mime_type = form.mime_type
        document.save()
        messages.success(request, "Документ загружен. Нажмите «Анализировать» для создания черновика.")
        return redirect("document_detail", pk=document.pk)
    return render(request, "cases/form.html", {"form": form, "heading": "Загрузить документ", "submit": "Загрузить",
                                               "note": "Загрузите PDF, Word (.docx) или фото (PNG, JPEG), не больше 10 МБ. Сайт сам читает текст из Word и PDF. Файл доступен только владельцу дела."})


@login_required
def document_detail(request, pk):
    document = get_object_or_404(Document.objects.select_related("case"), pk=pk, case__owner=request.user)
    extraction = DocumentExtraction.objects.filter(document=document).first()
    form = ExtractionForm(instance=extraction) if extraction else None
    return render(request, "cases/document_detail.html", {"document": document, "extraction": extraction, "form": form,
        "gemini_ready": bool(os.getenv("GEMINI_API_KEY")),
        "findings": extraction.findings.all() if extraction else [],
        "proposed_deadlines": extraction.raw_response.get("proposed_deadlines", []) if extraction else []})


@login_required
def document_scan(request, pk):
    """Результат сканирования: что сайт сам прочитал из файла, без ИИ. Ничего не сохраняется и не меняется."""
    document = get_object_or_404(Document.objects.select_related("case"), pk=pk, case__owner=request.user)
    if not document.file:
        raise Http404
    with document.file.open("rb") as handle:
        scan = scan_file(handle.read(), document.mime_type)
    return render(request, "cases/document_scan.html", {"document": document, "scan": scan})


@login_required
def document_update(request, pk):
    document = get_object_or_404(Document.objects.select_related("case"), pk=pk, case__owner=request.user)
    form = DocumentTitleForm(request.POST or None, instance=document)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Название документа обновлено.")
        return redirect("document_detail", pk=document.pk)
    return render(request, "cases/form.html", {
        "form": form, "heading": "Редактировать документ", "submit": "Сохранить изменения",
        "note": "Здесь изменяется название. Исходный файл и результаты анализа сохраняются.",
        "back_url": reverse("document_detail", args=[document.pk]),
    })


@login_required
def document_delete(request, pk):
    document = get_object_or_404(Document.objects.select_related("case"), pk=pk, case__owner=request.user)
    if request.method == "POST":
        case_pk = document.case_id
        storage = document.file.storage
        file_name = document.file.name
        with transaction.atomic():
            document.delete()
            if file_name:
                transaction.on_commit(lambda: _delete_stored_files([(storage, file_name)]))
        messages.success(request, "Документ и результаты его анализа удалены.")
        return redirect("case_detail", pk=case_pk)
    return render(request, "cases/confirm_delete.html", {
        "heading": "Удалить документ?", "object_name": document.title,
        "warning": "Будут удалены исходный файл, результат анализа, найденные риски и сроки.",
        "can_delete": True, "cancel_url": reverse("document_detail", args=[document.pk]),
    })


@login_required
def document_download(request, pk):
    document = get_object_or_404(Document, pk=pk, case__owner=request.user)
    if not document.file:
        raise Http404
    return FileResponse(document.file.open("rb"), as_attachment=True, filename=document.file.name.rsplit("/", 1)[-1],
                        content_type=document.mime_type)


@login_required
@require_POST
def document_analyze(request, pk):
    document = get_object_or_404(Document, pk=pk, case__owner=request.user)
    if document.status == Document.Status.CONFIRMED:
        messages.error(request, "Подтверждённый документ нельзя повторно анализировать.")
        return redirect("document_detail", pk=pk)
    try:
        with document.file.open("rb") as handle:
            result, raw, findings, deadlines = extract_document(handle.read(), document.mime_type)
    except AIUnavailable as exc:
        if document.status == Document.Status.ERROR:
            document.status = Document.Status.UPLOADED
            document.error_message = ""
            document.save(update_fields=["status", "error_message"])
        messages.error(request, str(exc))
        return redirect("document_detail", pk=pk)
    except Exception:
        logger.exception("Document analysis failed for document id=%s", document.pk)
        document.status = Document.Status.ERROR
        document.error_message = "Не удалось выполнить анализ. Проверьте файл и настройки Gemini."
        document.save(update_fields=["status", "error_message"])
        return redirect("document_detail", pk=pk)
    with transaction.atomic():
        extraction, _ = DocumentExtraction.objects.update_or_create(document=document, defaults={
            "document_type": result.document_type[:100], "parties": result.parties,
            "document_date": result.document_date[:40], "amount": result.amount[:100], "full_text": result.full_text,
            "raw_response": {**raw, "proposed_deadlines": [{"title": d["title"], "date": d["date"].isoformat(),
                                                               "quote": d["quote"]} for d in deadlines]},
            "confirmed_at": None, "confirmed_by": None,
        })
        extraction.findings.all().delete()
        ChecklistFinding.objects.bulk_create([ChecklistFinding(extraction=extraction, **item) for item in findings])
        document.status = Document.Status.DRAFT
        document.error_message = ""
        document.save(update_fields=["status", "error_message"])
    messages.success(request, "Черновик анализа готов. Проверьте его по исходному файлу и подтвердите.")
    return redirect("document_detail", pk=pk)


@login_required
@require_POST
def document_confirm(request, pk):
    document = get_object_or_404(Document, pk=pk, case__owner=request.user, status=Document.Status.DRAFT)
    extraction = get_object_or_404(DocumentExtraction, document=document)
    form = ExtractionForm(request.POST, instance=extraction)
    if not form.is_valid():
        return render(request, "cases/document_detail.html", {"document": document, "extraction": extraction,
            "form": form, "findings": extraction.findings.all(),
            "proposed_deadlines": extraction.raw_response.get("proposed_deadlines", [])}, status=400)
    with transaction.atomic():
        extraction = form.save(commit=False)
        extraction.confirmed_at = timezone.now()
        extraction.confirmed_by = request.user
        extraction.save()
        for finding in extraction.findings.all():
            if finding.quote and finding.quote not in extraction.full_text:
                finding.severity = "unknown"
                finding.quote = ""
                finding.suggestion = ""
                finding.save(update_fields=["severity", "quote", "suggestion"])
        Deadline.objects.filter(document=document).delete()
        for proposed in extraction.raw_response.get("proposed_deadlines", []):
            if proposed["quote"] in extraction.full_text:
                Deadline.objects.create(case=document.case, document=document, title=proposed["title"],
                                        due_date=proposed["date"], quote=proposed["quote"])
        document.status = Document.Status.CONFIRMED
        document.save(update_fields=["status"])
    messages.success(request, "Карточка подтверждена; проверенные сроки добавлены в дело.")
    return redirect("document_detail", pk=pk)


@login_required
@require_POST
def ask_question(request, case_pk):
    case = get_object_or_404(Case, pk=case_pk, owner=request.user)
    form = QuestionForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Введите вопрос длиной до 1000 символов.")
        return redirect("case_detail", pk=case_pk)
    documents = [{"id": doc.pk, "title": doc.title, "text": doc.extraction.full_text}
                 for doc in case.documents.filter(status=Document.Status.CONFIRMED).select_related("extraction")
                 if hasattr(doc, "extraction") and doc.extraction.full_text]
    try:
        answer, citations, raw = answer_question(form.cleaned_data["text"], documents)
    except AIUnavailable as exc:
        messages.error(request, str(exc))
        return redirect("case_detail", pk=case_pk)
    except Exception:
        messages.error(request, "Не удалось получить ответ ИИ. Проверьте настройки Gemini.")
        return redirect("case_detail", pk=case_pk)
    Question.objects.create(case=case, user=request.user, text=form.cleaned_data["text"], answer=answer,
                            citations=citations, raw_response=raw)
    return redirect("case_detail", pk=case_pk)
