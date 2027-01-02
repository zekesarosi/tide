import os

from . import bay, compare, drivers, forecast, pacific, scores, surge

# The forecast uses the surge feed, and the drivers the forecast: in that order.
ALL = [bay.JOB, surge.JOB, forecast.JOB, drivers.JOB, scores.JOB, pacific.JOB]
if os.environ.get("PRIVATE_STORE") and os.environ.get("COMPARE_URL"):
    ALL.append(compare.JOB)
