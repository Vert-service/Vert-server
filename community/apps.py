from django.apps import AppConfig


class CommunityConfig(AppConfig):
    name = 'community'

    def ready(self):
        from django.db import transaction
        from django.db.models.signals import post_save

        from .models import Notification
        from . import push

        def push_on_create(sender, instance, created, **kwargs):
            if created:
                transaction.on_commit(lambda: push.send_push(instance.user, instance.title, instance.body))

        post_save.connect(push_on_create, sender=Notification, dispatch_uid='notification_push', weak=False)
