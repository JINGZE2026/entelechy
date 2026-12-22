# L6 Engineering: Deployment Guide

This document describes how to deploy Entelechy in various environments.

## Prerequisites

- Docker 20.10+
- Docker Compose 2.0+
- Python 3.9+ (for local development)
- Access to LLM APIs (OpenAI, Anthropic, etc.)

## Local Development

### Option 1: Direct Python

```bash
# Clone repository
git clone https://github.com/entelechy-ai/entelechy.git
cd entelechy

# Create virtual environment
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -e ".[dev]"

# Set API keys
export OPENAI_API_KEY="your-key-here"
export ANTHROPIC_API_KEY="your-key-here"

# Run CLI
entelechy chat

# Run API server
entelechy serve --host 0.0.0.0 --port 8000
```

### Option 2: Docker Compose (Recommended)

```bash
# Clone repository
git clone https://github.com/entelechy-ai/entelechy.git
cd entelechy

# Create local secret files (the directory is gitignored)
mkdir -p secrets
chmod 700 secrets
printf '%s' 'your-openai-key-here' > secrets/openai_api_key
python -c 'import secrets; print(secrets.token_hex(32))' > secrets/device_token
chmod 600 secrets/*

# Start services
docker-compose up -d

# Check logs
docker-compose logs -f api

# Stop services
docker-compose down
```

## Production Deployment

### Option 1: Docker

```bash
# Build image
docker build -t entelechy-agent:latest .

# Run container
docker run -d \
  --name entelechy \
  -p 8000:8000 \
  -e OPENAI_API_KEY_FILE=/run/secrets/openai_api_key \
  -e ENTELECHY_DEVICE_TOKEN_FILE=/run/secrets/device_token \
  -e ENTELECHY_ENV=production \
  -v $(pwd)/secrets:/run/secrets:ro \
  -v $(pwd)/data:/app/data \
  -v $(pwd)/logs:/app/logs \
  entelechy-agent:latest
```

### Option 2: Kubernetes (Optional)

```yaml
# deployment.yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: entelechy
spec:
  replicas: 3
  selector:
    matchLabels:
      app: entelechy
  template:
    metadata:
      labels:
        app: entelechy
    spec:
      containers:
      - name: entelechy
        image: entelechy-agent:latest
        ports:
        - containerPort: 8000
        env:
        - name: OPENAI_API_KEY_FILE
          value: /run/secrets/openai_api_key
        - name: ENTELECHY_DEVICE_TOKEN_FILE
          value: /run/secrets/device_token
        - name: ENTELECHY_ENV
          value: "production"
        volumeMounts:
        - name: data
          mountPath: /app/data
        - name: logs
          mountPath: /app/logs
        - name: secrets
          mountPath: /run/secrets
          readOnly: true
        livenessProbe:
          httpGet:
            path: /health
            port: 8000
          initialDelaySeconds: 30
          periodSeconds: 10
        readinessProbe:
          httpGet:
            path: /health
            port: 8000
          initialDelaySeconds: 5
          periodSeconds: 5
      volumes:
      - name: data
        persistentVolumeClaim:
          claimName: entelechy-data
      - name: logs
        persistentVolumeClaim:
          claimName: entelechy-logs
      - name: secrets
        secret:
          secretName: entelechy-secrets
```

## Monitoring

### Prometheus Metrics

Entelechy exposes Prometheus metrics at `/metrics` endpoint.

```bash
# Configure Prometheus to scrape Entelechy
# Add to prometheus.yml:
scrape_configs:
  - job_name: 'entelechy'
    static_configs:
      - targets: ['localhost:8000']
```

### Health Checks

Entelechy provides health check endpoint at `/health`.

```bash
# Check health
curl http://localhost:8000/health

# Expected response:
# {
#   "status": "healthy",
#   "checks": {
#     "database": {"status": "healthy", "message": "..."},
#     "llm": {"status": "healthy", "message": "..."}
#   }
# }
```

## Security Considerations

1. **API keys and device tokens**: Never commit credentials to version control.
   Prefer mounted secret files (`OPENAI_API_KEY_FILE`, provider-specific
   `*_API_KEY_FILE`, and `ENTELECHY_DEVICE_TOKEN_FILE`) so credentials do not
   appear in Compose interpolation, process listings, or image layers. A
   non-loopback API bind fails closed unless a device token is pre-provisioned.

2. **Sandbox**: Enable Docker sandbox for untrusted code execution:
   ```python
   from entelechy.core.sandbox import Sandbox, SandboxConfig, SandboxLevel
   sandbox = Sandbox(SandboxConfig(level=SandboxLevel.DOCKER))
   ```

3. **Network Isolation**: Use whitelist network policy for sandbox:
   ```python
   SandboxConfig(
       network=NetworkPolicy.WHITELIST,
       allowed_domains=["pypi.org", "api.openai.com"]
   )
   ```

4. **Resource Limits**: Set memory and CPU limits for sandbox:
   ```python
   SandboxConfig(memory_limit="512m", cpu_limit=1.0, timeout=30)
   ```

## Performance Tuning

1. **LLM Caching**: Enable response caching:
   ```python
   AgentConfig(llm=LlmConfig(cache_responses=True))
   ```

2. **Tool Result Caching**: Enable tool result caching:
   ```python
   AgentConfig(tools=ToolConfig(cache_ttl=300.0))
   ```

3. **Memory Optimization**: Adjust working memory window:
   ```python
   AgentConfig(memory=MemoryConfig(working_window=10))
   ```

4. **Concurrency**: Use async API for high throughput:
   ```python
   await agent.run_async("Your prompt here")
   ```

## Troubleshooting

### Issue: API server fails to start

**Check**: Logs in `logs/` directory
**Fix**: Ensure API keys are set correctly

### Issue: Docker container exits immediately

**Check**: `docker logs <container-id>`
**Fix**: Ensure `ENTELECHY_ENV` is set and API keys are available

### Issue: Performance is slow

**Check**: Metrics at `/metrics` endpoint
**Fix**: Enable caching, adjust memory window, use async API

### Issue: Sandbox fails

**Check**: Docker is installed and running
**Fix**: Install Docker or switch to `SandboxLevel.SUBPROCESS`

## Support

For issues and questions:
- GitHub Issues: https://github.com/entelechy-ai/entelechy/issues
- Documentation: https://entelechy.readthedocs.io/
