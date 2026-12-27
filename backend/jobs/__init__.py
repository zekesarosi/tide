from . import bay, drivers, forecast, pacific, scores, surge

# The forecast uses the surge feed, and the drivers the forecast: in that order.
ALL = [bay.JOB, surge.JOB, forecast.JOB, drivers.JOB, scores.JOB, pacific.JOB]
