pipeline {
    agent any

    parameters {
        string(
            name: 'TARGET_PATH',
            defaultValue: '.',
            description: 'Path to audit (use test_codebases/ecommerce_platform with clean ruleset to demo self-heal)'
        )
        choice(
            name: 'RULESET',
            choices: ['archon', 'clean', 'mvc', 'layered'],
            description: 'Architecture ruleset preset'
        )
        string(
            name: 'THRESHOLD',
            defaultValue: '100.0',
            description: 'Minimum passing Architecture Health Score (0-100)'
        )
        choice(
            name: 'APPROVAL_CHANNEL',
            choices: ['auto', 'remote', 'jenkins-ui', 'none'],
            description: 'auto uses remote WhatsApp/ntfy/Discord + mobile UI if configured, else Jenkins UI input'
        )
        string(
            name: 'APPROVAL_API_URL',
            defaultValue: 'https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io',
            description: 'Archon API URL hosting /api/ci/approvals mobile diff viewer & WhatsApp webhook'
        )
        choice(
            name: 'HEAL_PROVIDER',
            choices: ['auto', 'omnikey', 'groq', 'gemini', 'openai', 'nvidia', 'freellmapi'],
            description: 'LLM provider for self-healing'
        )
        string(
            name: 'HEAL_MODEL',
            defaultValue: '',
            description: 'Optional model override for self-healing'
        )
        choice(
            name: 'MAX_HEAL_ATTEMPTS',
            choices: ['3', '1', '2', '4', '5'],
            description: 'Max LangGraph self-healing attempts'
        )
        string(
            name: 'APPROVAL_TIMEOUT_MINUTES',
            defaultValue: '30',
            description: 'Minutes to wait for approval'
        )
        booleanParam(
            name: 'DEPLOY_TO_AZURE',
            defaultValue: false,
            description: 'Deploy updated containers to Azure Container Apps after audit passes'
        )
    }

    environment {
        REPO_DIR = '/workspace'
        CI_OUT_DIR = '/var/jenkins_home/archon_ci_out'
        VENV_DIR = '/var/jenkins_home/.archon-jenkins-venv'
        ARCHON_SKIP_JENKINS_TRIGGER = '1'
        PYTHONUNBUFFERED = '1'
    }

    stages {
        stage('Setup Python Environment') {
            steps {
                script {
                    sh '''
                        set -euo pipefail
                        cd "${REPO_DIR}"
                        mkdir -p "${CI_OUT_DIR}" "${CI_OUT_DIR}/heal"
                        REQ_HASH=$(sha256sum requirements.txt pyproject.toml | sha256sum | awk '{print $1}')
                        if [ ! -x "${VENV_DIR}/bin/python" ] || [ ! -f "${VENV_DIR}/.archon_ready" ] || [ "$(cat "${VENV_DIR}/.archon_ready")" != "${REQ_HASH}" ]; then
                            python3 -m venv "${VENV_DIR}"
                            "${VENV_DIR}/bin/pip" install --upgrade pip
                            "${VENV_DIR}/bin/pip" install -r requirements.txt
                            "${VENV_DIR}/bin/pip" install -e . --no-deps
                            echo "${REQ_HASH}" > "${VENV_DIR}/.archon_ready"
                        else
                            echo "Reusing cached ${VENV_DIR} (requirements.txt unchanged)."
                        fi
                    '''
                    def hasRemoteNotify = (
                        (env.NTFY_TOPIC ?: '').trim() ||
                        (env.DISCORD_WEBHOOK_URL ?: '').trim() ||
                        (env.DISCORD_BOT_TOKEN ?: '').trim() ||
                        (env.WHATSAPP_ACCESS_TOKEN ?: '').trim()
                    )
                    if (params.APPROVAL_CHANNEL == 'remote') {
                        env.EFFECTIVE_CHANNEL = 'remote'
                    } else if (params.APPROVAL_CHANNEL == 'auto') {
                        env.EFFECTIVE_CHANNEL = hasRemoteNotify ? 'remote' : 'jenkins-ui'
                    } else {
                        env.EFFECTIVE_CHANNEL = params.APPROVAL_CHANNEL
                    }
                    echo "Effective approval channel: ${env.EFFECTIVE_CHANNEL}"
                }
            }
        }

        stage('Conformance Audit') {
            steps {
                script {
                    def extraExcludes = ''
                    if (params.TARGET_PATH.trim() == '.' && params.RULESET == 'archon') {
                        extraExcludes = '-e test_codebases -e tests -e copilot_ide -e experiments -e kube-pred -e jenkins -e generation'
                    }
                    sh """
                        set -euo pipefail
                        cd "${REPO_DIR}"
                        "${VENV_DIR}/bin/archon" check "${params.TARGET_PATH}" -b "${params.RULESET}" -t "${params.THRESHOLD}" ${extraExcludes} -o "${CI_OUT_DIR}/audit_report.json" --no-fail
                        "${VENV_DIR}/bin/archon" check "${params.TARGET_PATH}" -b "${params.RULESET}" -t "${params.THRESHOLD}" ${extraExcludes} -o "${CI_OUT_DIR}/audit_report.md" --no-fail >/dev/null
                        "${VENV_DIR}/bin/archon" check "${params.TARGET_PATH}" -b "${params.RULESET}" -t "${params.THRESHOLD}" ${extraExcludes} -o "${CI_OUT_DIR}/audit_report.html" --no-fail >/dev/null
                    """

                    def parsed = sh(
                        script: """
                            "${VENV_DIR}/bin/python" -c "
import json
d = json.load(open('${CI_OUT_DIR}/audit_report.json'))
score = float(d.get('score', 0.0))
viols = len(d.get('violations') or [])
passed = (viols == 0 and score >= float('${params.THRESHOLD}'))
print(f'{score}|{viols}|{str(passed).lower()}')
"
                        """,
                        returnStdout: true
                    ).trim()
                    def parts = parsed.split('\\|', -1)
                    env.AUDIT_SCORE = parts[0]
                    env.AUDIT_VIOLATIONS = parts[1]
                    env.AUDIT_PASSED = parts[2]
                    env.HEAL_DECISION = 'none'
                    env.HEAL_VIOLATION_ID = ''
                    env.HEAL_READY = 'false'
                    env.ACCEPT_DECISION = 'none'
                    echo "Audit Score: ${env.AUDIT_SCORE}% | Violations: ${env.AUDIT_VIOLATIONS} | Passed: ${env.AUDIT_PASSED}"
                }
            }
        }

        stage('Gate 1b: Approve Passing Audit') {
            when {
                expression { return env.AUDIT_PASSED == 'true' }
            }
            steps {
                script {
                    if (env.EFFECTIVE_CHANNEL == 'remote') {
                        def timeoutSec = (params.APPROVAL_TIMEOUT_MINUTES.toInteger()) * 60
                        def rc = sh(
                            script: """
                                cd "${REPO_DIR}"
                                "${VENV_DIR}/bin/archon" ci-gate \
                                    --stage audit-pass \
                                    --api-url "${params.APPROVAL_API_URL}" \
                                    --audit-json "${CI_OUT_DIR}/audit_report.json" \
                                    --build-id "${env.BUILD_NUMBER}" \
                                    --build-url "${env.BUILD_URL ?: ''}" \
                                    --target "${params.TARGET_PATH}" \
                                    --timeout ${timeoutSec} \
                                    --decision-out "${CI_OUT_DIR}/gate1_pass_decision.json"
                            """,
                            returnStatus: true
                        )
                        if (rc != 0) {
                            error("Audit pass gate timed out or failed before a decision was received.")
                        }
                        def rawPass = sh(
                            script: "\"${VENV_DIR}/bin/python\" -c \"import json; d=json.load(open('${CI_OUT_DIR}/gate1_pass_decision.json')); print(f\\\"{d.get('action') or 'skip_fail'}|{d.get('actor') or 'reviewer'}\\\")\"",
                            returnStdout: true
                        ).trim()
                        def passParts = rawPass.split('\\|', -1)
                        if (passParts[0] == 'skip_fail') {
                            error("Build stopped by reviewer at Gate 1b.")
                        }
                        echo "Passing audit approved by ${passParts.length > 1 ? passParts[1] : 'reviewer'}."
                    } else {
                        echo "Audit passed cleanly (${env.AUDIT_SCORE}%)."
                    }
                }
            }
        }

        stage('Gate 1: Control Self-Heal') {
            when {
                expression { return env.AUDIT_PASSED != 'true' }
            }
            steps {
                script {
                    if (env.EFFECTIVE_CHANNEL == 'none') {
                        error("Conformance audit failed (${env.AUDIT_VIOLATIONS} violations, score ${env.AUDIT_SCORE}%) and APPROVAL_CHANNEL=none.")
                    } else if (env.EFFECTIVE_CHANNEL == 'remote') {
                        def timeoutSec = (params.APPROVAL_TIMEOUT_MINUTES.toInteger()) * 60
                        def rc = sh(
                            script: """
                                "${VENV_DIR}/bin/archon" ci-gate \
                                    --stage heal-control \
                                    --api-url "${params.APPROVAL_API_URL}" \
                                    --audit-json "${CI_OUT_DIR}/audit_report.json" \
                                    --build-id "${env.BUILD_NUMBER}" \
                                    --build-url "${env.BUILD_URL ?: ''}" \
                                    --target "${params.TARGET_PATH}" \
                                    --timeout ${timeoutSec} \
                                    --decision-out "${CI_OUT_DIR}/gate1_decision.json"
                            """,
                            returnStatus: true
                        )
                        if (rc != 0) {
                            error("Gate 1 timed out or failed before a decision was received.")
                        }
                        def rawDec = sh(
                            script: "\"${VENV_DIR}/bin/python\" -c \"import json; d=json.load(open('${CI_OUT_DIR}/gate1_decision.json')); print(f\\\"{d.get('action') or 'skip_fail'}|{d.get('violation_id') or ''}\\\")\"",
                            returnStdout: true
                        ).trim()
                        def decParts = rawDec.split('\\|', -1)
                        env.HEAL_DECISION = decParts[0]
                        env.HEAL_VIOLATION_ID = decParts.length > 1 ? decParts[1] : ''
                    } else {
                        def resp = input(
                            id: 'gate1-heal-control',
                            message: "Conformance audit found ${env.AUDIT_VIOLATIONS} violation(s) (${env.AUDIT_SCORE}% health). Control self-heal?",
                            parameters: [
                                choice(
                                    name: 'ACTION',
                                    choices: ['heal_all', 'heal_single', 'skip_fail', 'override_pass'],
                                    description: 'Choose whether to self-heal all, heal 1 violation, skip & fail, or override'
                                ),
                                string(
                                    name: 'VIOLATION_ID',
                                    defaultValue: '',
                                    description: 'Optional violation ID (source_module->target_module) when ACTION=heal_single'
                                )
                            ]
                        )
                        env.HEAL_DECISION = "${resp.ACTION}"
                        env.HEAL_VIOLATION_ID = "${resp.VIOLATION_ID ?: ''}"
                    }

                    echo "Gate 1 decision: ${env.HEAL_DECISION} (violation=${env.HEAL_VIOLATION_ID})"
                    if (env.HEAL_DECISION == 'skip_fail') {
                        error("Build stopped by reviewer at Gate 1 (skip_fail).")
                    } else if (env.HEAL_DECISION == 'override_pass') {
                        echo "Audit drift overridden by reviewer at Gate 1."
                    }
                }
            }
        }

        stage('Self-Heal (Sandbox Dry-Run)') {
            when {
                expression { return env.HEAL_DECISION in ['heal_all', 'heal_single'] }
            }
            steps {
                script {
                    def modeFlag = (env.HEAL_DECISION == 'heal_single') ? 'single' : 'all'
                    def violationArg = (modeFlag == 'single' && env.HEAL_VIOLATION_ID) ? "--violation \"${env.HEAL_VIOLATION_ID}\"" : ''
                    def modelArg = params.HEAL_MODEL?.trim() ? "--model \"${params.HEAL_MODEL.trim()}\"" : ''
                    def rc = sh(
                        script: """
                            cd "${REPO_DIR}"
                            "${VENV_DIR}/bin/archon" heal "${params.TARGET_PATH}" \
                                -b "${params.RULESET}" \
                                -m "${modeFlag}" \
                                ${violationArg} \
                                -p "${params.HEAL_PROVIDER}" \
                                ${modelArg} \
                                --max-attempts "${params.MAX_HEAL_ATTEMPTS}" \
                                -o "${CI_OUT_DIR}/heal"
                        """,
                        returnStatus: true
                    )
                    if (rc != 0) {
                        if (env.EFFECTIVE_CHANNEL == 'remote') {
                            sh """
                                "${VENV_DIR}/bin/archon" ci-gate --stage notify \
                                    --title "Archon Self-Heal #${env.BUILD_NUMBER} Failed" \
                                    --message "Sandbox self-healing did not produce verified patches for ${params.TARGET_PATH}."
                            """
                        }
                        error("Self-heal failed or produced no verified patches (exit code ${rc}).")
                    }
                    env.HEAL_READY = 'true'
                }
            }
        }

        stage('Gate 2: Review Diff & Accept Changes') {
            when {
                expression { return env.HEAL_READY == 'true' }
            }
            steps {
                script {
                    if (env.EFFECTIVE_CHANNEL == 'remote') {
                        def timeoutSec = (params.APPROVAL_TIMEOUT_MINUTES.toInteger()) * 60
                        def rc = sh(
                            script: """
                                "${VENV_DIR}/bin/archon" ci-gate \
                                    --stage accept-changes \
                                    --api-url "${params.APPROVAL_API_URL}" \
                                    --heal-report "${CI_OUT_DIR}/heal/heal_report.json" \
                                    --diff-file "${CI_OUT_DIR}/heal/heal_diff.patch" \
                                    --build-id "${env.BUILD_NUMBER}" \
                                    --build-url "${env.BUILD_URL ?: ''}" \
                                    --target "${params.TARGET_PATH}" \
                                    --timeout ${timeoutSec} \
                                    --decision-out "${CI_OUT_DIR}/gate2_decision.json"
                            """,
                            returnStatus: true
                        )
                        if (rc != 0) {
                            error("Gate 2 timed out or failed before acceptance decision.")
                        }
                        def rawAcc = sh(
                            script: "\"${VENV_DIR}/bin/python\" -c \"import json; d=json.load(open('${CI_OUT_DIR}/gate2_decision.json')); print(d.get('action') or 'reject')\"",
                            returnStdout: true
                        ).trim()
                        env.ACCEPT_DECISION = rawAcc
                    } else {
                        def summaryTxt = readFile("${CI_OUT_DIR}/heal/heal_summary.md")
                        echo summaryTxt
                        def chosen = input(
                            id: 'gate2-accept-changes',
                            message: 'Review verified self-heal diff (archived in heal_diff.patch) and decide:',
                            parameters: [
                                choice(
                                    name: 'DECISION',
                                    choices: ['accept_apply', 'accept_push', 'reject'],
                                    description: 'Apply changes to workspace, apply + commit/push branch, or reject'
                                )
                            ]
                        )
                        env.ACCEPT_DECISION = "${chosen}"
                    }

                    echo "Gate 2 decision: ${env.ACCEPT_DECISION}"
                    if (env.ACCEPT_DECISION == 'reject') {
                        error("Self-heal changes rejected by reviewer at Gate 2. Workspace left untouched.")
                    }
                }
            }
        }

        stage('Apply Approved Changes & Re-Verify') {
            when {
                expression { return env.ACCEPT_DECISION in ['accept_apply', 'accept_push'] }
            }
            steps {
                script {
                    def extraExcludes = ''
                    if (params.TARGET_PATH.trim() == '.' && params.RULESET == 'archon') {
                        extraExcludes = '-e test_codebases -e tests -e copilot_ide -e experiments -e kube-pred -e jenkins -e generation'
                    }
                    sh """
                        set -euo pipefail
                        cd "${REPO_DIR}"
                        "${VENV_DIR}/bin/archon" apply-heal "${CI_OUT_DIR}/heal/heal_report.json" --target "${params.TARGET_PATH}" --verify
                        "${VENV_DIR}/bin/archon" check "${params.TARGET_PATH}" -b "${params.RULESET}" -t "${params.THRESHOLD}" ${extraExcludes} -o "${CI_OUT_DIR}/post_heal_audit.json"
                        "${VENV_DIR}/bin/archon" check "${params.TARGET_PATH}" -b "${params.RULESET}" -t "${params.THRESHOLD}" ${extraExcludes} -o "${CI_OUT_DIR}/post_heal_audit.md" --no-fail >/dev/null
                        "${VENV_DIR}/bin/archon" check "${params.TARGET_PATH}" -b "${params.RULESET}" -t "${params.THRESHOLD}" ${extraExcludes} -o "${CI_OUT_DIR}/post_heal_audit.html" --no-fail >/dev/null
                    """

                    if (env.ACCEPT_DECISION == 'accept_push') {
                        sh '''
                            set -euo pipefail
                            cd "${REPO_DIR}"
                            BRANCH_NAME="archon/heal-build-${BUILD_NUMBER}"
                            git checkout -B "${BRANCH_NAME}"
                            git status --short
                            git add -A -- . ":(exclude)${CI_OUT_DIR}" ":(exclude)${VENV_DIR}"
                            if ! git diff --cached --quiet; then
                                git commit -m "fix(archon): apply verified self-heal patches (build #${BUILD_NUMBER})"
                                git format-patch -1 HEAD --stdout > "${CI_OUT_DIR}/healed_commit.patch"
                                if git remote get-url origin >/dev/null 2>&1; then
                                    git push -u origin "${BRANCH_NAME}" || echo "Warning: git push failed (check credentials or local file:// remote); healed_commit.patch archived."
                                fi
                            else
                                echo "No staged changes to commit."
                            fi
                        '''
                    }

                    if (env.EFFECTIVE_CHANNEL == 'remote') {
                        sh """
                            "${VENV_DIR}/bin/archon" ci-gate --stage notify \
                                --title "Archon Self-Heal #${env.BUILD_NUMBER} Applied" \
                                --message "Approved patches applied and re-verified cleanly on ${params.TARGET_PATH} (decision: ${env.ACCEPT_DECISION})."
                        """
                    }
                }
            }
        }

        stage('Conformance Test Suite') {
            steps {
                sh '''
                    set -euo pipefail
                    cd "${REPO_DIR}"
                    "${VENV_DIR}/bin/python" -m pytest conformance/tests cli/tests/test_ci_heal.py -q --junitxml="${CI_OUT_DIR}/junit.xml"
                '''
                sh '''
                    set -euo pipefail
                    mkdir -p archon_ci_out
                    cp -f "${CI_OUT_DIR}/junit.xml" archon_ci_out/junit.xml 2>/dev/null || true
                '''
                junit allowEmptyResults: true, testResults: 'archon_ci_out/junit.xml'
            }
        }

        stage('CD: Deploy to Azure Container Apps') {
            when {
                expression { return params.DEPLOY_TO_AZURE }
            }
            steps {
                sh '''
                    set -euo pipefail
                    cd "${REPO_DIR}"
                    bash copilot_ide/scripts/azure/update_azure.sh all
                '''
                script {
                    if (env.EFFECTIVE_CHANNEL == 'remote') {
                        sh """
                            "${VENV_DIR}/bin/archon" ci-gate --stage notify \
                                --title "Archon Azure Deploy #${env.BUILD_NUMBER} Complete" \
                                --message "Updated archon-ui, archon-arcgen, and archon-api deployed to Azure Container Apps."
                        """
                    }
                }
            }
        }
    }

    post {
        always {
            sh '''
                mkdir -p archon_ci_out
                cp -r "${CI_OUT_DIR}/." archon_ci_out/ 2>/dev/null || true
            '''
            archiveArtifacts artifacts: "archon_ci_out/**", allowEmptyArchive: true
        }
    }
}
