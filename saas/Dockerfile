# The notes SaaS. Built by the pipeline as saas:<commit sha> and deployed with `paas deploy`.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ .
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION
RUN useradd -r -u 10001 notes
USER notes
EXPOSE 8080
# 2 workers x 4 threads per replica; the PaaS adds replicas when the request rate grows
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT} --workers 2 --threads 4 --access-logfile - 'app:create_app()'"]
