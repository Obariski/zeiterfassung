# SAII Zeiterfassung

Projekt SAII HS2026 – Team Mael-Boris-Besart.

Einfache Zeiterfassung: Mitarbeitende stempeln Arbeitsbeginn und Arbeitsende, ein Adminbereich zeigt alle Zeiten.
Bereitstellung nach GitOps: **Git ist die Source of Truth**, Argo CD deployt den Stand aus `k8s/` auf den Kubernetes-Cluster in der Kundenumgebung (vmLM2).

## Ablauf (Commit bis Alarm)

~~
vmLM1 (Entwicklung) --git push--> GitHub (Repo)
GitHub Actions (CI): Image bauen -> ghcr.io/<owner>/zeiterfassung:<commit> -> Tag in k8s/app.yaml eintragen
Argo CD auf vmLM2: vergleicht k8s/ mit dem Cluster -> synchronisiert (Synced / Healthy)
vmLM2 (Kunde, k3s): Zeiterfassung + PostgreSQL -> Monitoring (Prometheus/Grafana, ELK) -> Mattermost
~~

## Inhalt

| Pfad | Zweck |
| --- | --- |
| `app/app.py` | Flask-App (Login, Stempeln, Adminbereich, `/health`), JSON-Logs auf stdout |
| `app/Dockerfile` | Container-Image (läuft als nicht-root Benutzer) |
| `k8s/` | Kubernetes-Manifeste: Namespace, PostgreSQL mit PersistentVolume, App mit NodePort 30080 |
| `argocd/application.yaml` | Argo-CD-Application (automatischer Sync, Self-Heal) |
| `.github/workflows/ci.yml` | CI-Pipeline: Build, Push in die Registry, Image-Tag aktualisieren |
| `monitoring/` | Prometheus/Grafana, ELK-Stack (Elasticsearch, Logstash, Kibana, Filebeat), Alert-Regel-Exporte |

## Secrets

Passwörter liegen **nicht** im Repository. Sie werden einmalig auf dem Cluster angelegt:

~~bash
kubectl create namespace zeiterfassung
kubectl -n zeiterfassung create secret generic zeiterfassung-secrets \
  --from-literal=db-password="$(openssl rand -hex 16)" \
  --from-literal=secret-key="$(openssl rand -hex 32)" \
  --from-literal=admin-password='<Admin-Passwort>' \
  --from-literal=demo-password='<Mitarbeiter-Passwort>'
~~

## Zugriff

- App: `http://192.168.120.60:30080` – Benutzer `admin` (Adminbereich) und `mitarbeiter`
- Health: `http://192.168.120.60:30080/health`

## Logs (für ELK)

Jede Aktion wird als JSON-Zeile geloggt, z. B.
`{"level":"WARNING","service":"zeiterfassung","message":"Login fehlgeschlagen","event_action":"app-login","event_outcome":"failure","user_name":"..."}`

## Umgebung (Projekt SAII HS2026)

| VM | Netz | IP | Rolle |
| --- | --- | --- | --- |
| if229-vmLF1 (IPFire) | WAN / LAN / DMZ | 10.55.199.31 / 192.168.110.4 / 192.168.120.4 | Firewall, Gateway |
| li264-vmLM1 | LAN | 192.168.110.60 | Entwicklung |
| li261-vmKL1 | LAN | 192.168.110.70 | Client LAN |
| li264-vmLM2 | DMZ | 192.168.120.60 | Kundenumgebung: k3s, Argo CD, Monitoring |
| li261-vmKL2 | DMZ | 192.168.120.70 | Admin-Arbeitsplatz (Browser, SSH, Tests) |
