import os
import uuid
from django.conf import settings
from django.core.files.storage import FileSystemStorage


class PrivateStorage(FileSystemStorage):
    """Files outside MEDIA_ROOT. They are never served by a public URL."""

    @property
    def base_location(self):
        return str(settings.PRIVATE_MEDIA_ROOT)

    @property
    def location(self):
        return os.path.abspath(self.base_location)


def private_storage():
    return PrivateStorage()

def random_upload_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"{instance._meta.model_name}/{instance.school_id}/{uuid.uuid4().hex}{ext}"