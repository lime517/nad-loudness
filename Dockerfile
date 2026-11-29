FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY loudness.py webui.py discover.py probe.py icon.svg ./

RUN mkdir -p /data && chown nobody:nogroup /data

EXPOSE 8787
USER nobody
CMD ["python", "loudness.py"]
