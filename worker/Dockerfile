FROM python:3.12-slim
WORKDIR /app
RUN useradd -m -u 10001 worker
COPY requirements.txt .
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.6.0
RUN pip install --no-cache-dir -r requirements.txt
RUN mkdir -p /home/worker/.cache/huggingface && chown -R worker:worker /home/worker/.cache
COPY models.py invoices.py decisions.py run.py ./
USER worker
ENV HF_HOME=/home/worker/.cache/huggingface
ENTRYPOINT ["python", "run.py"]
