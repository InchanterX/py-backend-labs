from src.core.config import get_settings
from src.infrastructure.celery_app import create_celery_app

app = create_celery_app(get_settings())
