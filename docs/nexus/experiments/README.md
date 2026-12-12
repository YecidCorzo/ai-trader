# Experimentos de NEXUS

Cada experimento tiene aquí su especificación pre-registrada (`NX-0000.json`) y una nota legible (`NX-0000-*.md`). La especificación se carga en el Knowledge Core con:

```sh
PYTHONPATH=backend python scripts/nexus/nexus_cli.py propose --file docs/nexus/experiments/NX-0001.json --actor "Product Owner"
```

La base de datos (`data/`) no se versiona en git; estos archivos sí, para que cualquier registro sea reproducible. Los resultados, positivos o negativos, se documentarán aquí cuando existan. No se borra ningún experimento.

| ID | Título | Estado |
|---|---|---|
| NX-0001 | Régimen de mercado con HMM gaussiano (migrado del PR #206) | PROPOSED (pendiente de aprobación) |
