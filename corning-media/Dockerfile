FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir data && chown 10001:10001 data
COPY --chown=10001:10001 app.py mapping.py queue_store.py worker.py source_reader.py user_session.py media_transfer.py ./
USER 10001:10001
CMD ["python","-u","app.py"]
