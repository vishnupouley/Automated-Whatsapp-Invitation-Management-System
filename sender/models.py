from django.db import models
from django.utils import timezone

class Contact(models.Model):
    name = models.CharField(max_length=255)
    phone_number = models.CharField(max_length=20, unique=True)
    # Remembers whether this contact is selected by default in the
    # "Main Process" recipient picker. Persisted via the "Save preferences"
    # action so the selection carries over to future invitations.
    is_selected = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

class Campaign(models.Model):
    title = models.CharField(max_length=255, blank=True)
    message = models.TextField()
    image = models.ImageField(upload_to='campaign_images/', null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=50, default='running', db_index=True) # running, completed

    def save(self, *args, **kwargs):
        if not self.title:
            self.title = f"Campaign - {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}"
        super().save(*args, **kwargs)

class CampaignLog(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('sent', 'Sent'),
        ('failed', 'Failed'),
        ('no_whatsapp', 'No WhatsApp')
    ]
    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name='logs')
    contact = models.ForeignKey(Contact, on_delete=models.CASCADE)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True)
    error_message = models.TextField(blank=True, null=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-sent_at', '-id']