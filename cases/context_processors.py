from .models import Case


def sidebar(request):
    """Данные для боковой панели: число дел и последние дела текущего пользователя."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    cases = Case.objects.filter(owner=user)
    return {"nav_recent_cases": list(cases.order_by("-created_at")[:5]), "nav_case_count": cases.count()}
