FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN groupadd --gid 10001 agent && useradd --uid 10001 --gid agent --create-home agent \
    && mkdir -p /var/lib/agent && chown agent:agent /var/lib/agent
COPY agent/ ./agent/
USER agent
ENV AGENT_DATA_DIR=/var/lib/agent
EXPOSE 8000
CMD ["uvicorn", "agent.api:app", "--host", "0.0.0.0", "--port", "8000"]
