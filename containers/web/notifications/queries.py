from notifications.models import Notification, NotificationSettings


def get_settings(user):
    return NotificationSettings.objects.filter(user=user).first() or NotificationSettings(user=user)


def get_bell(user):
    return Notification.objects.accessible_by(user).filter(kind__in=get_settings(user).bell)
