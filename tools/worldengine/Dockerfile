FROM python:3.12-slim-bookworm@sha256:782412e85d0f0984994c290652577d4018aff08145c85b262bb63dc0c7522254

# Preserve the reviewed compiler and its dependency resolution. The archived
# Release dates expire; signature verification remains enabled by Signed-By.
RUN printf '%s\n' \
      'Types: deb' \
      'URIs: https://snapshot.debian.org/archive/debian/20260907T000000Z/' \
      'Suites: bookworm bookworm-updates' \
      'Components: main' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg' \
      'Check-Valid-Until: no' \
      '' \
      'Types: deb' \
      'URIs: https://snapshot.debian.org/archive/debian-security/20260907T000000Z/' \
      'Suites: bookworm-security' \
      'Components: main' \
      'Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg' \
      'Check-Valid-Until: no' \
      > /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends g++=4:12.2.0-3 \
    && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:16930e6d76d4369870c9f61a3939088d5ae09433fd47c1fe3e1f30648b8de024 \
    https://codeload.github.com/Mindwerks/worldengine/tar.gz/b2adbb674afb381232097f126e548a8c133e4633 /tmp/worldengine.tar.gz
RUN python -m pip install --no-cache-dir setuptools==84.1.0 wheel==0.48.0 packaging==26.3 \
    && python -m pip install --no-cache-dir --no-build-isolation \
        numpy==2.5.3 protobuf==7.36.1 pypng==0.20220715.0 PyPlatec==1.4.3 /tmp/worldengine.tar.gz \
    && rm /tmp/worldengine.tar.gz
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY export.py /app/export.py
WORKDIR /output
ENTRYPOINT ["python", "/app/export.py"]
