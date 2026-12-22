# Agent de prix Cherry Blossom, version en ligne
FROM mcr.microsoft.com/playwright/python:v1.40.0-jammy
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
ENV AGENT_MODE=serveur \
    NAVIGATEUR_SANS_ECRAN=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    TZ=ICT-7
EXPOSE 8000
CMD ["python", "serveur_app.py"]
