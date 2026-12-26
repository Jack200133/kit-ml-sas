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

## Si GitHub Actions va a proponer modelos

Settings → Actions → General → Workflow permissions: marca «Allow GitHub Actions to create and approve pull requests». Sólo hace falta para que el reentrenamiento abra el pull request; la aprobación sigue siendo de una persona.

## Sin GitHub

Sirve cualquier servidor de git, o ninguno. `mlsas proponer VERSION` prepara la rama y el texto del cambio, y quien aprueba lo une o ejecuta `mlsas promover VERSION --aprobado-por "Su nombre"`.
