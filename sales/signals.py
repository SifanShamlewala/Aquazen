from django.dispatch import Signal

# Sent INSIDE the confirm-sale transaction: receivers (e.g. installation-job creation, Day 5) roll the sale back if they fail.
sale_confirmed = Signal()  # kwargs: sale, units (newly registered ROUnit list needing installation), user
