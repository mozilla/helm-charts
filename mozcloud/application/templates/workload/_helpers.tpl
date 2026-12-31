{{- /*
Determines if the workload has an NGINX sidecar.

Behaviors:

| nginx.enabled | workload w/hosts | response |
+---------------+------------------+----------+
| unset         | yes              | "true"   |
| unset         | no               | "false"  |
+---------------+------------------+----------+
| true          | yes              | "true"   |
| true          | no               | "true"   |
+---------------+------------------+----------+
| false         | yes              | "false"  |
| false         | no               | "false"  |

Params:
  config (dict): (required) The workload configuration for this workload.

Returns:
  (string) "true" when nginx.enabled, else "false" (see behaviors table).
*/ -}}
{{- define "mozcloud.workload.nginxEnabled" -}}
{{- if dig "nginx" "enabled" (not (empty .config.hosts)) .config -}}
true
{{- else -}}
false
{{- end -}}
{{- end -}}


{{- /*
Renders the NGINX ConfigMap resource for the NGINX sidecar.

Params:
  labels (dict):  (required) Labels object with .labels key.
  name (string):  (required) The workload name.

Returns:
  (string) YAML for the NGINX ConfigMap resource.
*/ -}}
{{- define "mozcloud.workload.nginxConfigMap" -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ .name }}-nginx
  labels:
    {{- .labels.labels | toYaml | nindent 4 }}
data:
  nginx.conf: |
    {{- include "workload.nginx.conf" . | nindent 4 }}
{{- end -}}


{{- /*
Renders all volume definitions for a pod template, including the NGINX
configmap volume (when enabled) and all user-defined volumes.

Used by both the workload pod template and the task (Job/CronJob) pod template;
task callers pass nginxEnabled false.

Chart-managed ConfigMaps will have preview mode prefixed names (see
mozcloud.preview.configMapName). Volume names remain unaffected.

Params:
  context (dict):              (required) The Helm root context.
  nginxConfigMapName (string): (optional) Name of the NGINX configmap. Required
                               when nginxEnabled is true; omit otherwise.
  nginxEnabled (bool):         (required) Whether the NGINX sidecar is enabled.
  volumes (dict):              (required) All volumes keyed by name.

Returns:
  (string) YAML list items for all volumes.
*/ -}}
{{- define "mozcloud.workload.volumes" -}}
{{- if .nginxEnabled }}
- name: nginx-conf
  configMap:
    name: {{ include "mozcloud.preview.configMapName" (dict "name" .nginxConfigMapName "context" .context) }}
{{- end }}
{{- range $volumeName, $volumeConfig := .volumes }}
{{- /* Skip nginx configmap volume since it's already added as nginx-conf above */ -}}
{{- $skip := false }}
{{- if and $.nginxEnabled $.nginxConfigMapName (eq $volumeConfig.type "configMap") }}
  {{- if eq $volumeName $.nginxConfigMapName }}
    {{- $skip = true }}
  {{- end }}
{{- end }}
{{- if not $skip }}
- name: {{ $volumeName }}
  {{- if eq $volumeConfig.type "persistentVolume" }}
  persistentVolumeClaim:
    claimName: {{ $volumeName }}
  {{- else if eq $volumeConfig.type "emptyDir" }}
  {{- if or $volumeConfig.medium $volumeConfig.sizeLimit }}
  emptyDir:
    {{- if $volumeConfig.medium }}
    medium: {{ $volumeConfig.medium }}
    {{- end }}
    {{- if $volumeConfig.sizeLimit }}
    sizeLimit: {{ $volumeConfig.sizeLimit }}
    {{- end }}
  {{- else }}
  emptyDir: {}
  {{- end }}
  {{- else if eq $volumeConfig.type "ephemeral" }}
  ephemeral:
    volumeClaimTemplate:
      spec:
        accessModes:
          {{- range $accessMode := $volumeConfig.accessModes }}
          - {{ $accessMode }}
          {{- end }}
        resources:
          requests:
            storage: {{ $volumeConfig.size }}
        storageClassName: {{ $volumeConfig.storageClassName | default "standard-rwo" }}
  {{- else if eq $volumeConfig.type "gcsFuseCsi" }}
  {{- include "mozcloud.volumes.gcsFuseCsi" (dict "config" $volumeConfig) | nindent 2 }}
  {{- else }}
  {{- if eq $volumeConfig.type "configMap" }}
  configMap:
    name: {{ include "mozcloud.preview.configMapName" (dict "name" $volumeName "context" $.context) }}
    {{- with $volumeConfig.items }}
    items:
      {{- toYaml . | nindent 6 }}
    {{- end }}
  {{- else if eq $volumeConfig.type "secret" }}
  secret:
    secretName: {{ $volumeName }}
    {{- with $volumeConfig.items }}
    items:
      {{- toYaml . | nindent 6 }}
    {{- end }}
  {{- end }}
  {{- end }}
{{- end }}
{{- end }}
{{- end -}}


{{- /*
Returns the Reloader (https://github.com/stakater/Reloader) auto-restart
annotation when enabled via .Values.reloader.enabled, the chart-wide default.
A workload's own reloader.enabled (true or false) overrides that default.
Applied to a workload's own resource annotations only (Deployment/
StatefulSet/Rollout), never the pod template, since that is what Reloader
watches.

Params:
  config (dict):  (required) The workload configuration for this workload.
  context (dict): (required) The Helm root context.

Returns:
  (string) YAML-encoded annotation key-value pair, or an empty string when
           disabled.
*/ -}}
{{- define "mozcloud.workload.reloaderAnnotation" -}}
{{- $chartDefault := dig "enabled" false (default dict .context.Values.reloader) -}}
{{- if dig "reloader" "enabled" $chartDefault (default dict .config) }}
reloader.stakater.com/auto: "true"
{{- end }}
{{- end -}}


{{- /*
Returns the scale target for a workload using its rendered name and type.

Params:
  name (string): (required) Rendered workload name.
  type (string): (optional) Workload type. Defaults to deployment.

Returns:
  (string) YAML-encoded Kubernetes scaleTargetRef.
*/ -}}
{{- define "mozcloud.workload.scaleTargetRef" -}}
{{- if eq .type "rollout" }}
apiVersion: argoproj.io/v1alpha1
kind: Rollout
{{- else if eq .type "statefulset" }}
apiVersion: apps/v1
kind: StatefulSet
{{- else }}
apiVersion: apps/v1
kind: Deployment
{{- end }}
name: {{ .name }}
{{- end -}}
