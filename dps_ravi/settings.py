from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent.parent

# ✅ Secret key - from environment variable
SECRET_KEY = os.environ.get('SECRET_KEY', 'django-insecure-r=zbwsre=)m72*ks4aaz78^smv#lq(vebp02z=hs#xovsdrtg+')

# ✅ Debug mode - False in production
DEBUG = os.environ.get('DEBUG', 'False').lower() in ('true', '1', 'yes')

# ✅ Allowed hosts
ALLOWED_HOSTS = os.environ.get('ALLOWED_HOSTS', '*').split(',')

# ✅ CSRF trusted origins for Vercel
CSRF_TRUSTED_ORIGINS = [
    'https://arooba.pythonanywhere.com',
    'https://vercel.app',
    'https://*.vercel.app',
]
# Add custom domain if provided
custom_domain = os.environ.get('CUSTOM_DOMAIN')
if custom_domain:
    CSRF_TRUSTED_ORIGINS.append(f'https://{custom_domain}')
# Extra trusted origins for local testing through a tunnel, e.g. CSRF_EXTRA_ORIGINS=https://*.trycloudflare.com
CSRF_TRUSTED_ORIGINS += [o.strip() for o in os.environ.get('CSRF_EXTRA_ORIGINS', '').split(',') if o.strip()]

# Salary config posts ~9 fields per employee (110+ staff = 1000+ fields, Django's default limit)
DATA_UPLOAD_MAX_NUMBER_FIELDS = 10000

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'accounts',
    'academics',
    'hr',
    'activity',
    'aiattendance',
]

# Live GPU attendance uses a WebSocket (Django Channels). Daphne first makes `manage.py runserver` serve
# HTTP + WebSocket. Both are optional: without them the page falls back to HTTP frames.
import importlib.util as _ilu
if _ilu.find_spec('channels') and _ilu.find_spec('daphne'):
    INSTALLED_APPS = ['daphne'] + INSTALLED_APPS + ['channels']
ASGI_APPLICATION = 'dps_ravi.asgi.application'

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'dps_ravi.middleware.TrialExpiryMiddleware',
    'activity.middleware.ActivityTrackingMiddleware',
]

ROOT_URLCONF = 'dps_ravi.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'dps_ravi.wsgi.application'

# ✅ Database configuration
# Use PostgreSQL in production if DATABASE_URL is provided, otherwise SQLite for development
DATABASE_URL = os.environ.get('DATABASE_URL')

if DATABASE_URL:
    # PostgreSQL for production (Vercel, Railway, etc.)
    import dj_database_url
    DATABASES = {
        'default': dj_database_url.config(
            default=DATABASE_URL,
            conn_max_age=600,
            conn_health_checks=True,
        )
    }
else:
    # SQLite for local development
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Karachi'
USE_I18N = True
USE_TZ = True

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'dps_ravi', 'media')

# ✅ Static files configuration for Vercel
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'dps_ravi' / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

# ✅ File uploads persist in the database: Vercel functions have a read-only
#    filesystem, so uploads cannot be written to MEDIA_ROOT at runtime.
STORAGES = {
    'default': {'BACKEND': 'academics.storage.DatabaseStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage'},
}

# ✅ WhiteNoise configuration
WHITENOISE_KEEP_APP_FILES = True
WHITENOISE_USE_FINDERS = True

# ✅ Custom user model
AUTH_USER_MODEL = 'accounts.User'

# ✅ Email credentials - from environment variables
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'True').lower() in ('true', '1', 'yes')
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', 'nafiaaziz.500@gmail.com').strip()
# Gmail App Passwords are shown as 'xxxx xxxx xxxx xxxx' (with spaces);
# strip spaces so a pasted value still authenticates.
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '').replace(' ', '').strip()
DEFAULT_FROM_EMAIL = EMAIL_HOST_USER
EMAIL_TIMEOUT = int(os.environ.get('EMAIL_TIMEOUT', '20'))
EMAIL_SSL_PORT = int(os.environ.get('EMAIL_SSL_PORT', '465'))
# Prefer STARTTLS (587); set EMAIL_USE_SSL=true + EMAIL_USE_TLS=false for port 465
EMAIL_USE_SSL = os.environ.get('EMAIL_USE_SSL', 'False').lower() in ('true', '1', 'yes')
# Optional: Resend HTTP API (recommended on Vercel — set RESEND_API_KEY in project env)
# Strip whitespace/newlines: pasted env values often carry trailing spaces.
RESEND_API_KEY = (os.environ.get('RESEND_API_KEY', '') or '').strip()
# Sender address for Resend. Must be on a domain verified in Resend, or the
# shared test address onboarding@resend.dev. Do NOT reuse the Gmail address here.
RESEND_FROM_EMAIL = (os.environ.get('RESEND_FROM_EMAIL', 'onboarding@resend.dev') or 'onboarding@resend.dev').strip()

LOGIN_URL = 'teacher_login'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
LOGOUT_REDIRECT_URL = '/'

# ✅ Vercel-specific settings
VERCEL = os.environ.get('VERCEL', False)
if VERCEL:
    # Use environment variables for sensitive data in production
    SECRET_KEY = os.environ.get('SECRET_KEY', SECRET_KEY)
    DEBUG = False
    ALLOWED_HOSTS = os.environ.get('ALLOWED_HOSTS', '*').split(',')


# Local GPU face server (gpu_server/) used by the GPU AI attendance page
AI_GPU_SERVER_URL = os.environ.get('AI_GPU_SERVER_URL', 'http://127.0.0.1:8001')
# WebSocket of the GPU server for live frames; empty = derived from AI_GPU_SERVER_URL (ws://.../ws/live)
AI_GPU_WS_URL = os.environ.get('AI_GPU_WS_URL', '')

LOGGING = globals().get('LOGGING') or {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'loggers': {'aiattendance.gpu': {'handlers': ['console'], 'level': 'INFO'}},
}
