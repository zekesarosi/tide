from . import ar, bay, forecast, places, radar, scores, stations, surge

# Quick ones first, so a slow or broken source never holds them up. The forecast uses the surge feed: after it.
ALL = [stations.JOB, places.JOB, radar.JOB, ar.JOB, bay.JOB, surge.JOB, forecast.JOB, scores.JOB]
