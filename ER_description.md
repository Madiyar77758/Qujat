# ЛЗ 4. Құжат — ИИ-помощник для юристов

Проект помогает юристу вести клиентов и дела, загружать документы,
получать результат анализа ИИ, проверять его, учитывать сроки и задавать
вопросы по документам дела.

Визуальная схема: `ER_Qujat.drawio`, открывается в diagrams.net / draw.io.
На схеме представлены реальные модели из `cases/models.py`.

## Сущности

У каждой модели приложения поле `id` — автоматически создаваемый первичный
ключ `BigAutoField`. Для внешних ключей в таблицах используется суффикс `_id`.

| Модель / таблица | Поля помимо id | Назначение |
| --- | --- | --- |
| User / auth_user | Встроенная модель Django: username, email, password и служебные поля | Пользователь системы, юрист |
| Client / cases_client | owner_id, name, contact, created_at | Клиент юриста |
| Case / cases_case | owner_id, client_id, title, description, created_at | Дело клиента |
| Document / cases_document | case_id, title, file, mime_type, status, error_message, uploaded_at | Документ, загруженный в дело |
| DocumentExtraction / cases_documentextraction | document_id, document_type, parties, document_date, amount, full_text, raw_response, confirmed_at, confirmed_by_id | Результат анализа документа ИИ и сведения о подтверждении юристом |
| ChecklistFinding / cases_checklistfinding | extraction_id, item, severity, quote, suggestion | Замечание к документу: пункт проверки, серьёзность, цитата и рекомендация |
| Deadline / cases_deadline | case_id, document_id, title, due_date, quote, created_at | Срок по делу с указанием документа-источника |
| Question / cases_question | case_id, user_id, text, answer, citations, raw_response, created_at | Вопрос пользователя по делу и ответ ИИ с цитатами |

`FileField` хранит в базе путь к файлу, а сам файл находится в папке `media`.
`JSONField` хранит структурированные данные: стороны документа, исходные
ответы ИИ и ссылки на цитаты. Поля `document_date` и `amount` в текущей модели
являются строками, а `Deadline.due_date` — датой.

## Связи

| Связь | Тип | Объяснение |
| --- | --- | --- |
| User → Client | 1:N | У пользователя может быть много клиентов; у клиента один владелец |
| User → Case | 1:N | У пользователя может быть много дел; у дела один владелец |
| Client → Case | 1:N | У клиента может быть много дел; каждое дело относится к одному клиенту |
| Case → Document | 1:N | В деле может быть много документов; документ относится к одному делу |
| Document → DocumentExtraction | 1:0..1 | У документа может ещё не быть анализа; после анализа есть одна карточка результата |
| User → DocumentExtraction (confirmed_by) | 1:N, необязательная ссылка | Пользователь может подтвердить несколько результатов; неподтверждённый результат не имеет подтверждающего пользователя |
| DocumentExtraction → ChecklistFinding | 1:N | У результата анализа может быть много замечаний |
| Case → Deadline | 1:N | В деле может быть несколько сроков |
| Document → Deadline | 1:N | Один документ может содержать несколько сроков |
| Case → Question | 1:N | По делу можно задать несколько вопросов |
| User → Question | 1:N | Пользователь может задать несколько вопросов |

Во всех связях 1:N родитель может пока не иметь дочерних записей.
Связи реализованы через `ForeignKey`, а связь документа с результатом
анализа — через `OneToOneField`.

При удалении через Django ORM:

- `PROTECT` у `Case.client` запрещает удалять клиента, у которого есть дела.
- `SET_NULL` у `DocumentExtraction.confirmed_by` очищает ссылку на удалённого
  подтверждающего пользователя.
- Остальные перечисленные ссылки используют `CASCADE` — удаление связанных
  дочерних объектов вместе с родительским объектом.

## Три результата ЛЗ 4

1. ER-описание: этот файл и `ER_Qujat.drawio`.
2. Модели Django ORM: `cases/models.py`.
3. Начальная миграция: `cases/migrations/0001_initial.py`, применена к
   существующему файлу SQLite `db.sqlite3`.

В SQLite имеются все семь таблиц приложения `cases` и служебные таблицы
пользователей, прав доступа, сессий и админки Django.

Проверка из папки `Qujat`:

```powershell
.\.venv\Scripts\python.exe manage.py showmigrations cases
```

Ожидаемый результат:

```text
cases
 [X] 0001_initial
```

Проверка относится к базе, выбранной настройкой `DATABASE_URL`.
Для этой лабораторной используется SQLite-файл `db.sqlite3`.
