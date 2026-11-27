FROM python:3.12-slim
WORKDIR /app
RUN useradd --create-home direto
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY templates templates
COPY static static
RUN mkdir -p /app/data && chown direto /app/data
USER direto
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
