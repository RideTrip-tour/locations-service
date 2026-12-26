from task_publisher import CeleryConnector

from app.celery.app import app as celery_app
from app.publishers.task_publisher import LocationTaskPublisher

celery_connector = CeleryConnector(producer=celery_app)

task_publisher = LocationTaskPublisher(
    connector=celery_connector,
)
