# Plantilla de Ficha Técnica de Vulnerabilidad (Taxonomía Maestra)

```markdown
### [FINDING_ID] <Título Conciso de la Vulnerabilidad o Fallo de Diseño>

- **Categoría y Ruta de Taxonomía:** `<Dominio>.<Subdominio>.<Clase>` (ej. `1.4.3 / 1.5.1 Memory Safety -> Buffer Copy without Checking Size of Input`)
- **Componente Afectado:** `[fichero:linea](file:///ruta/absoluta#L10-L20)` o `Endpoint HTTP / Tópico PubSub / Registro Hardware`
- **Causa Raíz / Debilidad:** Descripción técnica exacta de la debilidad (manejo inseguro de memoria, validación insuficiente de entradas, presuposición de confianza indebida, control de acceso faltante).
- **Condiciones de Ataque y Frontera de Confianza:**
  - *Frontera de Confianza Cruzada:* (ej. Internet -> Backend, Backend -> Firmware, Telemetría I2C -> Agente LLM).
  - *Prerrequisitos:* Nivel de privilegio requerido, acceso a red local, interacción del usuario (UI:N/R).
- **Impacto Potencial:**
  - *Lógico:* Exfiltración de datos, ejecución de código, omisión de autenticación.
  - *Ciberfísico / Seguridad de Vida:* Daños a actuadores mecánicos, sobrecalentamiento, inundación, trabajo en seco.
  - *Tríada CIA:* Confidencialidad (C), Integridad (I), Disponibilidad (A).
- **Severidad y Puntuación CVSS v3.1:** **<CRÍTICA / ALTA / MEDIA / BAJA> (Score)** `CVSS:3.1/AV:_/AC:_/PR:_/UI:_/S:_/C:_/I:_/A:_`
- **Nivel de Confianza:** `Confirmada (PoC/Inspección estática)` | `Alta` | `Media` | `Teórica / Requiere Validación en Hardware`
- **Identificadores Verificados:** [CWE-XXX](https://cwe.mitre.org/data/definitions/XXX.html), OWASP Top 10 (ej. A01:2021, LLM01:2025), CAPEC.
- **Remediación Recomendada:**
  - Parche a nivel de código fuente (eliminación de la causa raíz).
  - Controles compensatorios (defensa en profundidad, rate-limiting, interlocks físicos).
- **Test de Verificación / Regresión:** Código del test unitario, de integración o procedimiento de verificación sin efectos destructivos.
- **Riesgo Residual:** Evaluación del riesgo remanente tras aplicar la corrección recomendada.
- **Estado:** 🔴 `NUEVO` | 🟡 `PLANIFICADO` | ✅ `SOLVENTADO`
```
