import os
from pathlib import Path
from urllib.parse import unquote, urlparse

from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
DEBUG = os.getenv("DJANGO_DEBUG", "0") == "1"
# Секретный ключ подписывает сессии и CSRF-токены. Известного ключа в коде быть не должно:
# без DJANGO_SECRET_KEY сайт запустится только в режиме отладки.
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("Задайте DJANGO_SECRET_KEY в файле .env (длинная случайная строка).")
    SECRET_KEY = "unsafe-local-dev-key-only-for-debug"
ALLOWED_HOSTS = [host.strip() for host in os.getenv("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if host.strip()]
CSRF_TRUSTED_ORIGINS = [origin.strip() for origin in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",") if origin.strip()]

INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "cases",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware", "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware", "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "DIRS": [BASE_DIR / "templates"], "APP_DIRS": True,
              "OPTIONS": {"context_processors": ["django.template.context_processors.debug", "django.template.context_processors.request",
              "django.contrib.auth.context_processors.auth", "django.contrib.messages.context_processors.messages",
              "cases.context_processors.sidebar"]}}]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

database_url = os.getenv("DATABASE_URL", "sqlite:///db.sqlite3")
if database_url.startswith("sqlite:///"):
    db_path = database_url.removeprefix("sqlite:///")
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / db_path if db_path != ":memory:" else db_path}}
elif database_url.startswith(("postgres://", "postgresql://")):
    parsed = urlparse(database_url)
    DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", "NAME": parsed.path.lstrip("/"),
                             "USER": unquote(parsed.username or ""), "PASSWORD": unquote(parsed.password or ""),
                             "HOST": parsed.hostname or "localhost", "PORT": parsed.port or 5432}}
else:
    raise ValueError("DATABASE_URL must be sqlite:///... or postgresql://...")

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "ru"
TIME_ZONE = "Asia/Almaty"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_ROOT = BASE_DIR / "media"
MEDIA_URL = "media/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "case_list"
LOGOUT_REDIRECT_URL = "login"
DATA_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024

# ---- Защитные механизмы Django ----
# CSRF (CsrfViewMiddleware) и XFrameOptionsMiddleware подключены в MIDDLEWARE выше.
SECURE_CONTENT_TYPE_NOSNIFF = True       # браузер не «угадывает» тип файла (X-Content-Type-Options)
X_FRAME_OPTIONS = "DENY"                 # сайт нельзя открыть во фрейме (защита от clickjacking)
SECURE_REFERRER_POLICY = "same-origin"   # адрес страницы не передаётся на чужие сайты

# CSP (Content Security Policy): браузер выполняет скрипты и грузит ресурсы только с нашего сайта.
# Даже если чужой скрипт попал на страницу, браузер его не запустит (вторая линия защиты от XSS).
SECURE_CSP = {
    "default-src": [CSP.SELF],                # по умолчанию всё только с нашего сайта
    "script-src": [CSP.SELF],                 # скрипты только из файлов static/js, без встроенных
    "style-src": [CSP.SELF],                  # стили только из файлов static/css
    "style-src-attr": [CSP.UNSAFE_INLINE],    # исключение: style="width: ..." у полос прогресса
    "img-src": [CSP.SELF, "data:"],           # data: нужен для значка сайта (favicon)
    "object-src": [CSP.NONE],                 # без плагинов
    "base-uri": [CSP.SELF],                   # нельзя подменить базовый адрес страницы
    "form-action": [CSP.SELF],                # формы отправляются только на наш сайт
    "frame-ancestors": [CSP.NONE],            # сайт нельзя открыть во фрейме
}
SESSION_COOKIE_HTTPONLY = True           # JavaScript не может прочитать cookie сессии
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"          # чужие сайты не могут отправить cookie вместе с POST
CSRF_COOKIE_SAMESITE = "Lax"

# HTTPS включается на боевом сервере переменной DJANGO_HTTPS=1 (на локальном http она не нужна).
# Если сайт стоит за прокси (Render, Railway), дополнительно нужен SECURE_PROXY_SSL_HEADER.
USE_HTTPS = os.getenv("DJANGO_HTTPS", "0") == "1"
SESSION_COOKIE_SECURE = USE_HTTPS        # cookie уходят только по HTTPS
CSRF_COOKIE_SECURE = USE_HTTPS
SECURE_SSL_REDIRECT = USE_HTTPS          # http-запросы перенаправляются на https
SECURE_HSTS_SECONDS = 31536000 if USE_HTTPS else 0   # браузер год заходит только по https
SECURE_HSTS_INCLUDE_SUBDOMAINS = USE_HTTPS
SECURE_HSTS_PRELOAD = USE_HTTPS
