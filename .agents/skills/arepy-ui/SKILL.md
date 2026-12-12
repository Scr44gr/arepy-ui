---
name: arepy-ui
description: Construye, organiza y diagnostica interfaces con arepy-ui para juegos Arepy. Úsala con UIManager, árboles de Node, HUD, menús, modales, foco, entrada, localización, animación o rendimiento de layout.
---

# Construir interfaces con Arepy UI

## Identificar el punto de integración

Comprueba la versión y la ruta de `arepy_ui`, el modo de escala y quién instala la interfaz. Si el proyecto usa marcado AUI y ACSS, conserva sus plantillas y enlaces. Con un mundo de Arepy, instala un solo manager por mundo y construye los nodos una vez inicializado el runtime. Pasa una fábrica para retrasar la creación de textos y fuentes.

```python
from arepy_ui import Button, Node, UIManager

def install_pause_menu(world, request_pause):
    def build():
        pause = Button(
            "Pausa", on_click=request_pause, id="hud.pause",
            debug_role="button", debug_label="Alternar pausa",
        )
        return Node(id="hud", children=[pause])

    return UIManager.install(world, root=build)
```

`install` ya registra el recurso y los sistemas de UPDATE y RENDER_UI. Si el juego usa `from_engine` o `from_world`, localiza su actualización y dibujo manuales antes de migrar. Los campos debug_role y debug_label requieren la versión que los admite. En versiones anteriores conserva al menos el ID.

## Escalar por pantalla y responsabilidad

Usa las convenciones del proyecto. Introduce los siguientes límites cuando la vista, el estado y las animaciones cambien de forma independiente.

```text
ui/
  screen.py
  system.py
  theme.py
  i18n/
  widgets/item_icon.py
  inventory/
    hud.py
    state.py
    motion.py
  pause_menu/
    hud.py
    options.py
tests/ui/
  test_inventory_input.py
  test_pause_restore.py
```

- `screen.py` compone capas y decide qué panel está activo. `system.py` adapta datos del ECS y entrega órdenes. La vista recibe valores y emite intenciones. Mantén inventario, recompensas y otras reglas de juego en el dominio para que reconstruir una pantalla no reinicie la partida.
- Una vista pequeña puede vivir en un archivo. Extrae `widgets/` cuando varias pantallas compartan el comportamiento. Centraliza colores, tipografía, medidas y ajustes de movimiento que sí sean comunes.
- Usa `InventoryHUD`, `InventoryState`, `build_item_row`, `request_close` y `is_open` para distinguir vista, datos, construcción, acción y estado. Mantén los datos de sesión fuera del árbol si deben sobrevivir a un cambio de idioma.
- Define IDs estables como `inventory.item.<stable_id>.equip`. Incluye el ámbito del panel si hay varias instancias. Evita usar coordenadas, texto traducido, índices de listas reordenables o datos privados. Las etiquetas de diagnóstico se exportan tal cual.
- Al sustituir un árbol, conserva la pestaña, la selección y el desplazamiento relevantes. Libera el foco antiguo, cancela sus temporizadores y efectos, vuelve a enlazar el manager y recupera el foco cuando proceda. Prueba el cambio de idioma con el menú abierto.

## Layout, entrada y actualización

1. Elige medidas relativas o flex para el reparto del espacio y píxeles para elementos que requieran una cuadrícula exacta. Reserva posiciones absolutas para superposiciones. Comprueba ventana pequeña, formato ancho, cadenas largas y escala de fuente alta.
2. Actualiza propiedades concretas como `text_node.text` al cambiar los datos. Mantén el árbol entre fotogramas. Si cambian las medidas de un nodo personalizado usa `node.mark_dirty()`. Evita forzar un layout completo por un cambio de color.
3. Los hijos se dibujan en orden y compiten por entrada en orden inverso. Haz que un adorno deje pasar los clics con `pickable = False`. Usa `manager.show_modal`, `close_modal`, `request_focus` y `clear_focus` según el ciclo de vida de la pantalla.
4. Distingue bloqueo de controles y pausa de simulación. `manager.is_input_captured` se actualiza durante UPDATE. Un sistema INPUT anterior puede observar el estado del fotograma pasado. Si la decisión depende del clic actual, consume la intención del juego después de actualizar el manager y comprueba también menús abiertos o en transición.
5. Para dibujo personalizado usa `Canvas` con el rectángulo calculado. Prepara iconos estáticos una vez. Evita crear una textura por fotograma y libera recursos propios al salir del mundo. Mide el coste de render y layout por separado.

Con render textures disponibles, `Canvas(cache=True, ...)` pinta su callback en coordenadas locales y reutiliza la textura. El fondo y los hijos siguen vivos. Devuelve una clave inmutable desde `cache_key` o usa `invalidate()` al cambiar datos de dibujo. Al retirar un nodo manualmente llama a `release_cache()`. Evita esta opción dentro de pases recortados o de otra textura de render.

## Diagnosticar sin hacer clic a ciegas

Consulta `manager.debug_snapshot(max_nodes=256)`. En motores compatibles el mismo informe aparece en `world.debug_snapshot()["providers"]["ui"]`. Inspecciona `truncated` antes de asumir que falta un control. Revisa `issues` para encontrar UI_DUPLICATE_ID y compara sus rutas, incluidas las de modales.

Las coordenadas del informe son de layout, previas a desplazamiento y escala. `clickable` indica la presencia de un callback. Verifica visibilidad de ancestros, orden de capas, clipping, foco y captura antes de atribuir un fallo al botón. Usa el overlay de depuración para inspeccionar límites visuales.

Con el profiler disponible, observa `ui.layout`, el sistema de actualización de UI y RENDER_UI. Comprueba que una pantalla inactiva no recalcula su geometría cada fotograma. Prueba que abrir y cerrar un modal no active acciones detrás, que la selección sobreviva a una reconstrucción y que volver a la escena no duplique callbacks.
