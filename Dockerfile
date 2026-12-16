FROM python:3.12-slim

# Node.js do Claude Code i Codex (podwykonawcy na subskrypcjach)
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm git ca-certificates \
    && npm install -g @anthropic-ai/claude-code @openai/codex \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m forge
WORKDIR /app
COPY pyproject.toml ./
COPY agent_forge ./agent_forge
RUN pip install --no-cache-dir .
COPY config.yaml ./
USER forge
ENTRYPOINT ["forge"]
CMD ["status"]
