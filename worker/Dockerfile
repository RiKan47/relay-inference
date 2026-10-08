FROM python:3.12-slim
WORKDIR /app
RUN useradd -m -u 10001 worker
COPY requirements.txt .
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.6.0
RUN pip install --no-cache-dir -r requirements.txt
RUN mkdir -p /home/worker/.cache/huggingface && chown -R worker:worker /home/worker/.cache
COPY models.py invoices.py decisions.py health.py run.py ./
USER worker
HEALTHCHECK --interval=5s --timeout=3s --start-period=300s --retries=3 CMD python health.py
ENV HF_HOME=/home/worker/.cache/huggingface
ENTRYPOINT ["python", "run.py"]
