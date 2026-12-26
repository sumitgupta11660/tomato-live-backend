import logging
import time
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.db import connection, transaction, close_old_connections
from django.db.models import F
from django.utils import timezone
from dispatch.models import Job
from dispatch.services import dispatch_order, expire_offer

log = logging.getLogger(__name__)


def run_one():
    job_id = None
    try:
        with transaction.atomic():
            jobs = Job.objects.filter(run_at__lte=timezone.now()).order_by("run_at", "id")
            if connection.vendor == "postgresql":
                jobs = jobs.select_for_update(skip_locked=True)
            job = jobs.first()
            if not job:
                return False
            job_id = job.id
            if job.kind == "dispatch":
                dispatch_order(job.target)
            elif job.kind == "expire":
                expire_offer(job.target)
            else:
                raise ValueError("Unknown job kind")
            job.delete()
        return True
    except Exception as exc:
        log.exception("Job failed")
        if job_id:
            Job.objects.filter(pk=job_id).update(attempts=F("attempts")+1,
                last_error=str(exc)[:1000], run_at=timezone.now()+timedelta(seconds=5))
        return False


class Command(BaseCommand):
    help = "Consume durable dispatch and expiration jobs"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        if options["once"]:
            run_one()
            return
        try:
            while True:
                close_old_connections()
                if not run_one():
                    time.sleep(0.25)
        except KeyboardInterrupt:
            return
