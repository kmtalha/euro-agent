FROM python:3.12-slim

# Hosts such as Render and Cloud Run provide the PORT environment variable, which overrides this default.
# The default (7860) suits Hugging Face Spaces. The container runs as a non-root user with ID 1000.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=7860

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH

WORKDIR $HOME/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=user . .

EXPOSE 7860

# Secrets (GOOGLE_API_KEY etc.) are passed as environment variables by the hosting platform.
CMD ["sh", "-c", "uvicorn api:app --host 0.0.0.0 --port ${PORT}"]
