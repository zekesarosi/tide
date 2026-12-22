# Built by backend/deploy.sh from a folder holding only what the jobs need (see backend/context.sh).
FROM swift:6.1-noble AS cli
WORKDIR /src
COPY TideKit TideKit
RUN swift build -c release --package-path TideKit --product tide-cli --static-swift-stdlib \
 && install -D "$(swift build -c release --package-path TideKit --product tide-cli --static-swift-stdlib --show-bin-path)/tide-cli" /out/tide-cli

FROM python:3.13-slim-trixie
RUN apt-get update -q && apt-get install -y -q --no-install-recommends libcurl4t64 libxml2 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY --from=cli /out/tide-cli /usr/local/bin/tide-cli
COPY . .
RUN rm -rf TideKit && useradd -m app && mkdir -p research/tide-models/data /data && chown -R app research/tide-models /data
USER app
ENV TIDE_CLI=/usr/local/bin/tide-cli STORE=/data PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "backend/run.py"]
CMD ["tick"]
