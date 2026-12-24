import os

from django.apps import AppConfig
import logging

from wstore.store_commons.http_timeout import install_default_timeout

logger = logging.getLogger("wstore.default_logger")


def register_signals():
    from django.contrib.auth.models import User
    from django.db.models.signals import post_save
    from django.dispatch import receiver

    # weak=False: nothing else keeps a reference to this local function
    @receiver(post_save, sender=User, dispatch_uid="user_profile", weak=False)
    def create_user_profile(sender, instance, created, **kwargs):
        from wstore.models import Organization, UserProfile

        if created:
            # Create a private organization for the user
            default_organization = Organization.objects.get_or_create(name=instance.username)
            default_organization[0].managers.append(instance.pk)
            default_organization[0].save()

            profile, created = UserProfile.objects.get_or_create(
                user=instance,
                current_roles=["customer"],
                current_organization=default_organization[0],
            )
            if instance.first_name and instance.last_name:
                profile.complete_name = instance.first_name + " " + instance.last_name
                profile.save()


class WstoreConfig(AppConfig):
    name = "wstore"
    verbose_name = "WStore"

    def ready(self):
        import sys

        from django.conf import settings
        from django.core.exceptions import ImproperlyConfigured

        from wstore.models import Context
        from wstore.store_commons.utils.url import is_valid_url

        # Creates a new user profile when an user is created
        # post_save.connect(create_user_profile, sender=User)
        register_signals()
        install_default_timeout()

        testing = sys.argv[1:2] == ["test"] or sys.argv[1:2] == ["migrate"]
        if not testing:
            # Validate that a correct site and local_site has been provided
            if not is_valid_url(settings.SITE) or not is_valid_url(settings.LOCAL_SITE):
                raise ImproperlyConfigured("SITE and LOCAL_SITE settings must be a valid URL")

            # Create context object if it does not exists
            if not len(Context.objects.all()):
                Context.objects.create(failed_cdrs=[], failed_upgrades=[])

            self._create_indexes()
            if self._runs_as_server(sys.argv):
                self._start_webhook_listener()

    @staticmethod
    def _runs_as_server(argv):
        """The queue workers belong to the server: a management command that started them
        would take bills from the queue and stop before processing them"""
        program = os.path.basename(argv[0]) if argv else ""
        if program in ("manage.py", "django-admin"):
            return argv[1:2] == ["runserver"]
        return True

    def _create_indexes(self):
        """Create MongoDB indexes for performance optimization"""
        try:
            from wstore.store_commons.database import get_database_connection

            db = get_database_connection()

            existing_indexes = db.wstore_order.index_information()

            if 'customer_bill_idx' not in existing_indexes:
                # index the customerBill element inside Order.contract to speed up the searching
                db.wstore_order.create_index(
                [("contracts.customer_bill.id", 1)],
                name="customer_bill_idx"
                )
                logger.info("Created customer_bill_idx index on wstore_order")

            payment_indexes = db.wstore_paymentrecord.index_information()
            if "payment_customer_bill_unique_idx" not in payment_indexes:
                db.wstore_paymentrecord.create_index(
                    [("customerBill_id", 1)], name="payment_customer_bill_unique_idx", unique=True
                )
                logger.info("Created payment_customer_bill_unique_idx on wstore_paymentrecord")

        except Exception as e:
            # Don't fail startup if index creation fails
            logger.warning(f"Could not create indexes: {e}")

        self._create_cb_queue_indexes()

    def _create_cb_queue_indexes(self):
        """Indexes backing customer bill webhook deduplication (see CBListener)"""
        from wstore.store_commons.database import get_database_connection

        try:
            queue = get_database_connection().wstore_cb_queue
            if "cb_queue_cb_id_unique_idx" not in queue.index_information():
                # Previous versions queued one entry per duplicated hub delivery: keep
                # the oldest entry of each customer bill before enforcing uniqueness
                duplicates = queue.aggregate([
                    {"$group": {"_id": "$cb_id", "ids": {"$push": "$_id"}, "count": {"$sum": 1}}},
                    {"$match": {"count": {"$gt": 1}}},
                ])
                removed = 0
                for dup in duplicates:
                    extra_ids = sorted(dup["ids"])[1:]
                    removed += queue.delete_many({"_id": {"$in": extra_ids}}).deleted_count
                if removed:
                    logger.info(f"Removed {removed} duplicated entries from wstore_cb_queue")

                queue.create_index([("cb_id", 1)], name="cb_queue_cb_id_unique_idx", unique=True)
                logger.info("Created cb_queue_cb_id_unique_idx on wstore_cb_queue")

        except Exception as e:
            # Don't fail startup: without the unique index concurrent deliveries
            # may still produce duplicate entries
            logger.warning(f"Could not create unique cb_id index on wstore_cb_queue: {e}")

        try:
            queue = get_database_connection().wstore_cb_queue
            if "cb_queue_expire_at_ttl_idx" not in queue.index_information():
                # Only processed (done) entries carry expireAt
                queue.create_index([("expireAt", 1)], name="cb_queue_expire_at_ttl_idx", expireAfterSeconds=0)
                logger.info("Created cb_queue_expire_at_ttl_idx on wstore_cb_queue")

        except Exception as e:
            logger.warning(f"Could not create TTL index on wstore_cb_queue: {e}")

    def _start_webhook_listener(self):
        """Initialize customer bill webhook listener and workers"""
        try:
            from wstore.charging_engine.cb_webhook.cb_workers_service import CBWorkersService

            service = CBWorkersService()
            service.start()
            service.listen()

            logger.info("Customer bill webhook listener started successfully")

        except Exception as e:
            logger.warning(f"FAILED starting customer bill webhook listener: {e}")
            raise Exception("Webhook startup failure")
