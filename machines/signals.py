from django.dispatch import Signal

# Sent when a machine becomes Active for the first time (installation completed or registered as active).
unit_activated = Signal()  # kwargs: unit, user
