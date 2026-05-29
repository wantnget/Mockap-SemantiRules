# Traductor MT103 → pacs.008 con Validación Semántica

## Estructura del proyecto

```
002/
├── translate002.py          # Orquestador principal del flujo
├── semantic103.py           # Motor de evaluación de reglas semánticas
├── Config/
│   ├── Flows.json           # Acciones por tipo de mensaje
│   └── Validate.json        # Gramática y reglas semánticas
├── entry/
│   └── PR09_MT103_PACS008.txt   # Mensaje MT103 de prueba
├── destiny/                     # Salidas generadas
```

---

## Configuración de rutas — ANTES de ejecutar

Abrir `translate002.py` y ajustar las tres rutas según el equipo:

```python
# Líneas 20-22 de translate002.py
ubicationEntry   = r"C:\ruta\a\tu\carpeta\entry"
ubicationDestiny = r"C:\ruta\a\tu\carpeta\destiny"
ubicationDb      = r"C:\ruta\a\tu\carpeta\Config"
```

> Las carpetas `entry/` y `destiny/` deben existir antes de ejecutar.

---

## Ejecución local

```bash
python translate002.py
```

### Solo semántica

```bash
python semantic103.py entry/PR09_MT103_PACS008.txt --out destiny
```

---

## Resultado esperado

```json
{
  "messageType:MT103": {
    "semanticID": "008",
    "input": "PR09_MT103_PACS008.txt",
    "ok": true,
    "rule_total": true,
    "results": [
      { "field": "23B", "rule": 1, "status": "CUMPLE", "when": "true" },
      { "field": "32A", "rule": 1, "status": "CUMPLE", "when": "true" },
      { "field": "32A", "rule": 2, "status": "CUMPLE", "when": "true" },
      { "field": "32A", "rule": 3, "status": "CUMPLE", "when": "true" },
      { "field": "32A", "rule": 4, "status": "CUMPLE", "when": "true" },
      { "field": "71A", "rule": 1, "status": "CUMPLE", "when": "true" }
    ]
  }
}
```

| Status      | Significado                                      |
| ----------- | ------------------------------------------------ |
| `CUMPLE`    | El campo pasa la regla semántica                 |
| `NO CUMPLE` | El campo no pasa — `rule_total` queda en `false` |

---

La Function se dispara automáticamente y escribe los resultados en el container `destiny`.
