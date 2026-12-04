from django.core.management.base import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = "Показывает таблицы проекта и внешние ключи из реальной базы данных."

    def handle(self, *args, **options):
        tables = sorted(
            name for name in connection.introspection.table_names()
            if name.startswith("cases_")
        )
        self.stdout.write(self.style.SUCCESS("ТАБЛИЦЫ ПРОЕКТА QUJAT"))
        relations = []
        with connection.cursor() as cursor:
            for table in tables:
                columns = connection.introspection.get_table_description(cursor, table)
                constraints = connection.introspection.get_constraints(cursor, table)
                primary_keys = {
                    column
                    for item in constraints.values() if item.get("primary_key")
                    for column in item["columns"]
                }
                fields = [
                    column.name + (" [PK]" if column.name in primary_keys else "")
                    for column in columns
                ]
                self.stdout.write(table + ": " + ", ".join(fields))
                for item in constraints.values():
                    target = item.get("foreign_key")
                    if not target:
                        continue
                    source_columns = item["columns"]
                    unique = any(
                        constraint.get("unique")
                        and constraint["columns"] == source_columns
                        for constraint in constraints.values()
                    )
                    kind = "1:1" if unique else "N:1"
                    relations.append(
                        table + "." + ",".join(source_columns)
                        + " -> " + target[0] + "." + target[1]
                        + " [" + kind + "]"
                    )

        self.stdout.write("\n" + self.style.SUCCESS("СВЯЗИ В БАЗЕ ДАННЫХ"))
        for relation in relations:
            self.stdout.write(relation)
        self.stdout.write("\nPK — первичный ключ. Стрелка — внешний ключ.")
        self.stdout.write("N:1 — много записей ссылаются на одну; 1:1 — ссылка уникальна.")
        self.stdout.write("Если ссылка допускает NULL, связанная запись может отсутствовать.")
