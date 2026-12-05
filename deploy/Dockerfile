FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt requirements-firebase.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-firebase.txt \
    && groupadd --gid 10001 analytics \
    && useradd --uid 10001 --gid 10001 --no-create-home analytics \
    && install -d -o analytics -g analytics -m 700 /state
COPY --chown=10001:10001 *.py model_rules.json rules.json ./
COPY --chown=10001:10001 scripts/ scripts/
COPY --chown=10001:10001 kp-analytics/ kp-analytics/
USER 10001:10001
CMD ["python", "serve_analytics.py", "--host", "0.0.0.0", "--port", "3000", "--admin-state", "/state"]
