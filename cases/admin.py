from django.contrib import admin
from .models import Case, ChecklistFinding, Client, Deadline, Document, DocumentExtraction, Question

for model in (Client, Case, Document, DocumentExtraction, ChecklistFinding, Deadline, Question):
    admin.site.register(model)
