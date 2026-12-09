from django.contrib import admin, messages

from .models import EligibleEmail, PurchasedEmail


@admin.register(EligibleEmail)
class EligibleEmailAdmin(admin.ModelAdmin):
    list_display = ("email", "signal_label", "amount", "is_active", "note", "created_at", "updated_at")
    list_editable = ("is_active",)          # toggle straight from the list page
    list_filter = ("is_active", "signal", "created_at")
    search_fields = ("email", "note")
    ordering = ("-created_at",)
    readonly_fields = ("created_at", "updated_at")
    list_per_page = 50
    actions = ["activate_selected", "deactivate_selected"]

    fieldsets = (
        ("Who", {"fields": ("email", "is_active")}),
        (
            "Signal shown to this user",
            {
                "fields": ("signal", "amount"),
                "description": "The user will see ONLY this signal on the Trading Signal page, "
                               "at exactly this USD amount.",
            },
        ),
        ("Internal", {"fields": ("note",)}),
        ("Timestamps", {"fields": ("created_at", "updated_at")}),
    )

    @admin.display(description="Signal", ordering="signal")
    def signal_label(self, obj):
        return obj.signal_name

    @admin.action(description="Mark selected emails as ACTIVE (eligible)")
    def activate_selected(self, request, queryset):
        n = queryset.update(is_active=True)
        self.message_user(request, f"{n} email(s) activated.", messages.SUCCESS)

    @admin.action(description="Mark selected emails as INACTIVE (not eligible)")
    def deactivate_selected(self, request, queryset):
        n = queryset.update(is_active=False)
        self.message_user(request, f"{n} email(s) deactivated.", messages.WARNING)


@admin.register(PurchasedEmail)
class PurchasedEmailAdmin(admin.ModelAdmin):
    list_display = ("email", "is_active", "note", "created_at", "updated_at")
    list_editable = ("is_active",)          # toggle straight from the list page
    list_filter = ("is_active", "created_at")
    search_fields = ("email", "note")
    ordering = ("-created_at",)
    readonly_fields = ("created_at", "updated_at")
    list_per_page = 50
    actions = ["activate_selected", "deactivate_selected"]

    fieldsets = (
        (None, {"fields": ("email", "is_active", "note")}),
        ("Timestamps", {"fields": ("created_at", "updated_at")}),
    )

    @admin.action(description="Mark selected emails as ACTIVE (visible to frontend)")
    def activate_selected(self, request, queryset):
        n = queryset.update(is_active=True)
        self.message_user(request, f"{n} email(s) activated.", messages.SUCCESS)

    @admin.action(description="Mark selected emails as INACTIVE (hidden from frontend)")
    def deactivate_selected(self, request, queryset):
        n = queryset.update(is_active=False)
        self.message_user(request, f"{n} email(s) deactivated.", messages.WARNING)