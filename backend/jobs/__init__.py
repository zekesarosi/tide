from . import ar, bay, forecast, scores, sierra, stations, surge

# Quick ones first, so a slow or broken source never holds them up. The forecast uses the surge feed: after it.
ALL = [stations.JOB, sierra.JOB, ar.JOB, bay.JOB, surge.JOB, forecast.JOB, scores.JOB]
