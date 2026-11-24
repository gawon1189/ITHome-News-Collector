FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY job.py processing.py crawler.py excel_utils.py brand_dictionary.py mail_view.py ./
COPY config/ ./config/
COPY prompts/ ./prompts/
COPY schemas/ ./schemas/
COPY templates/ ./templates/
USER 65532:65532
ENTRYPOINT ["python", "job.py"]
