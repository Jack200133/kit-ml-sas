# GitHub: repositorio privado y rama protegida

Unir un pull request que cambia `modelos/campeon` es lo que pone un modelo en uso. Por eso la rama principal necesita que otra persona apruebe.

## Crear el repositorio

En la página (New repository → **Private**, sin README) o con `gh`:

```bash
gh repo create MI-ORGANIZACION/mi-proyecto --private --source . --remote origin
git push -u origin main
```

## Proteger la rama principal

Settings → Rules → Rulesets → New branch ruleset, para la rama por defecto:

- Require a pull request before merging, con al menos 1 aprobación.
- Dismiss stale approvals when new commits are pushed.
- Require review from Code Owners.
- Block force pushes y Restrict deletions.

Con un plan gratuito, las reglas de rama no se aplican en repositorios privados. Si no se pueden activar, acuerden la regla por escrito en `AGENTS.md` y dilo con claridad: es un acuerdo, no un candado.

## Quién aprueba

Crea `.github/CODEOWNERS` con los usuarios de GitHub de quienes aprueban:

```text
/modelos/campeon.yaml   @USUARIO-QUE-APRUEBA
/modelos/campeon/       @USUARIO-QUE-APRUEBA
/proyecto.yaml          @USUARIO-QUE-APRUEBA
```

`proyecto.yaml` también, porque ahí están el error aceptable y la alerta: aflojarlos es otra forma de aprobar un modelo.

## Cambiar un programa cuando ya hay un modelo en uso

Un cambio en `sas/` o en `proyecto.yaml` mueve las predicciones igual que cambiar de modelo. Por eso va en una rama y otra persona lo ve antes:

```bash
git switch -c arreglo-descuento
git add sas docs catalogo proyecto.yaml
git commit -m "Descuento: la fuente lo manda en porcentaje desde marzo"
git push -u origin arreglo-descuento
```

Mira `git status` antes de seguir: si queda algo del arreglo sin guardar, por ejemplo un parámetro nuevo, el programa fallará donde corre. Después, `git switch main`: si la corrida programada usa esta misma carpeta, toma lo que haya en ella a esa hora.

En el pull request cuenta qué cambió, desde cuándo y qué alerta se fue al repetir el corte. No prometas que el error baja ya: se mide con lo que se entregó antes del arreglo.

`src/variables.py` es otra cosa: el modelo en uso lleva su propia copia, así que un cambio ahí no tiene efecto hasta entrenar y aprobar otro.

## Si GitHub Actions va a proponer modelos

Settings → Actions → General → Workflow permissions: marca «Allow GitHub Actions to create and approve pull requests». Sólo hace falta para que el reentrenamiento abra el pull request; la aprobación sigue siendo de una persona.

## Sin GitHub

Sirve cualquier servidor de git, o ninguno.

- **Un modelo:** `mlsas proponer VERSION` prepara la rama y el texto del cambio, y quien aprueba lo une o ejecuta `mlsas promover VERSION --aprobado-por "Su nombre"`.
- **Un programa:** la misma rama de arriba, sin `git push`. Quien aprueba lee `git diff main...arreglo-descuento` y, si está de acuerdo, la une: `git merge arreglo-descuento`, parado en `main`. Anota quién lo aprobó en `docs/decisiones.md`.
