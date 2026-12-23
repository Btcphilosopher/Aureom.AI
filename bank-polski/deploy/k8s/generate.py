"""Writes base/services.yaml: the thirteen services differ only in their name. `generate.py --check` fails when the file is out of date."""
import sys
from pathlib import Path

SERVICES = ["identity", "core", "accounts", "payments", "lending", "treasury", "fx", "investment", "compliance", "risk", "accounting", "customer", "reporting"]
TEMPLATE = """apiVersion: apps/v1
kind: Deployment
metadata: {{ name: {name}, labels: {{ app: {name}, tier: service }} }}
spec:
  replicas: 2
  selector: {{ matchLabels: {{ app: {name} }} }}
  strategy: {{ rollingUpdate: {{ maxUnavailable: 0, maxSurge: 1 }} }}
  template:
    metadata:
      labels: {{ app: {name}, tier: service }}
      annotations: {{ prometheus.io/scrape: "true", prometheus.io/port: "8000", prometheus.io/path: /metrics }}
    spec:
      serviceAccountName: bankpolski
      automountServiceAccountToken: false
      securityContext: {{ runAsNonRoot: true, runAsUser: 10001, seccompProfile: {{ type: RuntimeDefault }} }}
      topologySpreadConstraints:
        - {{ maxSkew: 1, topologyKey: topology.kubernetes.io/zone, whenUnsatisfiable: ScheduleAnyway, labelSelector: {{ matchLabels: {{ app: {name} }} }} }}
      containers:
        - name: {name}
          image: bankpolski/backend
          envFrom: [{{ configMapRef: {{ name: bankpolski }} }}, {{ secretRef: {{ name: bankpolski-app }} }}]
          env: [{{ name: BP_SERVICE, value: {name} }}]
          ports: [{{ name: http, containerPort: 8000 }}]
          startupProbe: {{ httpGet: {{ path: /health/live, port: http }}, periodSeconds: 2, failureThreshold: 60 }}
          livenessProbe: {{ httpGet: {{ path: /health/live, port: http }}, periodSeconds: 15, timeoutSeconds: 5 }}
          readinessProbe: {{ httpGet: {{ path: /health/ready, port: http }}, periodSeconds: 5, timeoutSeconds: 3 }}
          lifecycle: {{ preStop: {{ sleep: {{ seconds: 5 }} }} }}
          resources: {{ requests: {{ cpu: 100m, memory: 192Mi }}, limits: {{ memory: 768Mi }} }}
          securityContext: {{ allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {{ drop: [ALL] }} }}
          volumeMounts: [{{ name: tmp, mountPath: /tmp }}]
      volumes: [{{ name: tmp, emptyDir: {{ medium: Memory, sizeLimit: 64Mi }} }}]
---
apiVersion: v1
kind: Service
metadata: {{ name: {name}, labels: {{ app: {name} }} }}
spec: {{ selector: {{ app: {name} }}, ports: [{{ name: http, port: 8000, targetPort: http }}] }}
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata: {{ name: {name} }}
spec:
  scaleTargetRef: {{ apiVersion: apps/v1, kind: Deployment, name: {name} }}
  minReplicas: 2
  maxReplicas: 6
  metrics: [{{ type: Resource, resource: {{ name: cpu, target: {{ type: Utilization, averageUtilization: 70 }} }} }}]
---
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata: {{ name: {name} }}
spec: {{ minAvailable: 1, selector: {{ matchLabels: {{ app: {name} }} }} }}
"""
text = "# Written by ../generate.py - do not edit.\n" + "---\n".join(TEMPLATE.format(name=n) for n in SERVICES)
target = Path(__file__).parent / "base" / "services.yaml"
if "--check" in sys.argv:
    raise SystemExit(0 if target.read_text() == text else "base/services.yaml is out of date: run deploy/k8s/generate.py")
target.write_text(text)
