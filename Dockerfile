# One image for the gateway and for the stand-in that plays the model providers. compose.yaml says which one runs.
FROM astral/uv:0.11.32-python3.13-trixie-slim@sha256:fb576a1ff0c6b967e8b466695af934e34161c4a99c2fbfb859261d4a24d4a8d3

ENV PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /lab

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY gateway ./gateway
COPY parcel_desk ./parcel_desk
COPY standin ./standin

ENV PATH="/lab/.venv/bin:$PATH"
RUN useradd --system lab
USER lab
EXPOSE 8000
CMD ["uvicorn", "--factory", "parcel_desk.service:gateway_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
