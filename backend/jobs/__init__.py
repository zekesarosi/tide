from . import bay, forecast, scores, surge

# The forecast uses the surge feed: after it.
ALL = [bay.JOB, surge.JOB, forecast.JOB, scores.JOB]
