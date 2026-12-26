import logging

from task_publisher import BaseTaskPublisher, PublishResult

logger = logging.getLogger(__name__)


class LocationTaskPublisher(BaseTaskPublisher):
    async def delete_favorite_locations(
        self,
        location_id: int,
        countdown: int | None = None,
    ) -> PublishResult:
        return await self._publish(
            queue="profile",
            task_name="profile.delete_favorite_locations",
            kwargs={"location_id": location_id},
            countdown=countdown,
        )
