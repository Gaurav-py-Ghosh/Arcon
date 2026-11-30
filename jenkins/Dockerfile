FROM jenkins/jenkins:lts

USER root

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-venv \
    python3-pip \
    git \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN git config --system --add safe.directory '*' \
    && git config --system user.name "Archon CI" \
    && git config --system user.email "archon-ci@local"

RUN jenkins-plugin-cli --plugins \
    workflow-aggregator \
    git \
    pipeline-stage-view \
    junit \
    configuration-as-code \
    job-dsl \
    credentials-binding

ENV JAVA_OPTS="-Djenkins.install.runSetupWizard=false" \
    CASC_JENKINS_CONFIG="/usr/share/jenkins/ref/casc_configs/jcasc.yaml"

COPY jcasc.yaml /usr/share/jenkins/ref/casc_configs/jcasc.yaml

USER jenkins
