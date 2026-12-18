from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from apps.core.models import TenantModel


class Item(TenantModel):
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=30)
    category = models.CharField(max_length=100, blank=True)
    unit = models.CharField(max_length=20, default="pcs")
    reorder_level = models.PositiveIntegerField(default=0, help_text="0 means no low-stock alert.")
    quantity = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["school", "code"], name="uniq_item_code_per_school"),
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"

    @property
    def is_low(self):
        return self.reorder_level > 0 and self.quantity <= self.reorder_level


class StockMovement(TenantModel):
    class Kind(models.TextChoices):
        IN = "in", "Stock in"
        OUT = "out", "Stock out"
        ADJUST = "adjust", "Adjustment"

    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    delta = models.IntegerField()
    balance_after = models.PositiveIntegerField()
    note = models.CharField(max_length=255, blank=True)
    moved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-id"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Stock movements are immutable.")
        if self.school_id and self.item.school_id != self.school_id:
            raise ValueError("The item must belong to the same school.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Stock movements cannot be deleted.")


class Asset(TenantModel):
    class Status(models.TextChoices):
        IN_USE = "in_use", "In use"
        REPAIR = "repair", "Under repair"
        DISPOSED = "disposed", "Disposed"

    tag = models.CharField(max_length=20)
    name = models.CharField(max_length=150)
    category = models.CharField(max_length=100, blank=True)
    location = models.CharField(max_length=100, blank=True)
    purchase_date = models.DateField(null=True, blank=True)
    cost = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0"))],
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.IN_USE, db_index=True)
    status_note = models.CharField(max_length=255, blank=True)
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["tag"]
        constraints = [
            models.UniqueConstraint(fields=["school", "tag"], name="uniq_asset_tag_per_school"),
        ]

    def __str__(self):
        return f"{self.tag} {self.name}"