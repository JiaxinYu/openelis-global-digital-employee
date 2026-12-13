// Spanish (es) strings for the Digital MT widget. Keys must match the English dictionary
// exactly (enforced by __tests__/localeFollow.test.js).
const es = {
  "digitalEmployee.title": "Digital MT",
  "digitalEmployee.launcher.ariaLabel": "Abrir Digital MT",
  "digitalEmployee.launcher.closeAriaLabel": "Cerrar Digital MT",
  "digitalEmployee.launcher.connected": "conectado",
  "digitalEmployee.launcher.offline": "sin conexión",
  "digitalEmployee.launcher.unread": "{count} notificaciones sin leer",
  "digitalEmployee.header.expandWide": "Ampliar vista (760 px)",
  "digitalEmployee.header.collapseNarrow": "Vista compacta (420 px)",
  "digitalEmployee.header.close": "Cerrar",
  "digitalEmployee.header.newChat": "Nueva conversación",
  "digitalEmployee.header.fontSize": "Tamaño del texto",
  "digitalEmployee.header.fontSizeAria": "Elegir el tamaño del texto",
  "digitalEmployee.fontSize.small": "Pequeño",
  "digitalEmployee.fontSize.standard": "Estándar",
  "digitalEmployee.fontSize.large": "Grande",
  "digitalEmployee.fontSize.xlarge": "Muy grande",

  "digitalEmployee.status.online": "En línea",
  "digitalEmployee.status.offline": "Sin conexión",
  "digitalEmployee.status.privacyLocal": "Solo local",
  "digitalEmployee.status.privacyHybrid":
    "Híbrido de desarrollo (PHI censurada)",
  "digitalEmployee.offline.title": "El servicio Digital MT no está disponible",
  "digitalEmployee.offline.description":
    "Los flujos de trabajo principales de OpenELIS siguen funcionando al 100 %. Reintente cuando el servicio del asistente esté disponible.",
  "digitalEmployee.offline.retry": "Reintentar conexión",

  "digitalEmployee.tabs.chat": "Conversación",
  "digitalEmployee.tabs.schedules": "Programaciones",
  "digitalEmployee.tabs.alerts": "Alertas e informes",
  "digitalEmployee.tabs.settings": "Ajustes y auditoría",

  "digitalEmployee.chat.placeholder":
    "Pida análisis, programaciones, alertas o ayuda con formularios...",
  "digitalEmployee.chat.send": "Enviar",
  "digitalEmployee.guard.locked":
    "Su cuenta está suspendida por abuso de consultas. La entrada está bloqueada hasta {time}.",
  "digitalEmployee.guard.lockedPlaceholder": "Suspendido - entrada bloqueada",
  "digitalEmployee.rating.question":
    "¿Cómo valora el rendimiento general de Digital MT esta semana?",
  "digitalEmployee.rating.starLabel": "{n} de 3 estrellas",
  "digitalEmployee.rating.commentLabel": "Comentario opcional",
  "digitalEmployee.rating.commentPlaceholder":
    "Comentario opcional (máx. 500 caracteres). No introduzca información de pacientes.",
  "digitalEmployee.rating.submit": "Enviar",
  "digitalEmployee.rating.skip": "Omitir",
  "digitalEmployee.rating.thanks":
    "¡Gracias por su opinión! Le preguntaremos de nuevo la próxima semana.",
  "digitalEmployee.rating.skipped":
    "Omitido. Le preguntaremos de nuevo la próxima semana.",
  "digitalEmployee.rating.pickStars": "Elija de 1 a 3 estrellas.",
  "digitalEmployee.rating.error":
    "No se pudo guardar su valoración. Inténtelo de nuevo más tarde.",
  "digitalEmployee.chat.thinking": "Analizando la solicitud...",
  "digitalEmployee.chat.welcomeTitle":
    "¿Cómo puedo ayudar hoy a su laboratorio?",
  "digitalEmployee.chat.welcomeSubtitle":
    "Ejecute análisis de solo lectura, programe informes y monitores, o previsualice rellenados seguros de formularios (nunca se envía automáticamente).",
  "digitalEmployee.chat.quickPromptsLabel": "Acciones rápidas",
  "digitalEmployee.chat.prompt.volume":
    "Mostrar el volumen semanal del laboratorio",
  "digitalEmployee.chat.prompt.tat": "Analizar el resumen de TAT",
  "digitalEmployee.chat.prompt.overdue": "Revisar pruebas atrasadas",
  "digitalEmployee.chat.prompt.schedule":
    "Programar un informe TAT semanal cada lunes a las 08:00",
  "digitalEmployee.chat.prompt.formFill":
    "Rellenar los campos del formulario actual",
  "digitalEmployee.chat.prompt.todo": "Mostrar mi resumen de tareas del día",
  "digitalEmployee.chat.legacyNotice":
    "Esta es una página JSP heredada. El rellenado directo de formularios no está disponible aquí, pero los análisis y las consultas siguen totalmente admitidos.",
  "digitalEmployee.chat.pageContextBadge":
    "Página: {route} ({count} campos rellenables)",
  "digitalEmployee.chat.noAutoSubmitNotice":
    "Política de seguridad: el envío automático está estrictamente desactivado. Revise los campos rellenados y pulse Guardar/Enviar manualmente.",
  "digitalEmployee.chat.navigateTo": "Ir a {label}",
  "digitalEmployee.chat.errorGeneric": "No se pudo procesar la solicitud.",

  "digitalEmployee.hitl.tier1Badge": "Nivel 1 · Rellenado directo",
  "digitalEmployee.hitl.tier2Badge": "Nivel 2 · Requiere confirmación",
  "digitalEmployee.hitl.tier3Badge": "Nivel 3 · Doble confirmación",
  "digitalEmployee.hitl.noAutoSubmitTag": "Sin envío automático",
  "digitalEmployee.hitl.confirmFormFill": "Aplicar al formulario",
  "digitalEmployee.hitl.confirmAction": "Confirmar acción",
  "digitalEmployee.hitl.rejectAction": "Rechazar",
  "digitalEmployee.hitl.undoFill": "Deshacer rellenado",
  "digitalEmployee.hitl.statusPending": "Pendiente de su confirmación",
  "digitalEmployee.hitl.statusConfirmed": "Confirmada y ejecutada",
  "digitalEmployee.hitl.statusApplied":
    "Aplicada al formulario (requiere envío manual)",
  "digitalEmployee.hitl.statusUndone": "Rellenado revertido",
  "digitalEmployee.hitl.statusRejected": "Rechazada",
  "digitalEmployee.hitl.statusExpired": "Caducada",
  "digitalEmployee.hitl.statusFailed": "Error de ejecución",
  "digitalEmployee.hitl.colField": "Campo",
  "digitalEmployee.hitl.colChange": "Actual → Propuesto",
  "digitalEmployee.hitl.colStatus": "Estado",
  "digitalEmployee.hitl.ready": "Listo",
  "digitalEmployee.hitl.skipped": "Omitido",
  "digitalEmployee.hitl.emptyVal": "(vacío)",
  "digitalEmployee.hitl.secretOnceTitle":
    "Secreto de firma del webhook (se muestra una sola vez)",
  "digitalEmployee.hitl.secretOnceHint":
    "Copie y guarde ahora este secreto HMAC-SHA256. No se podrá recuperar de nuevo.",
  "digitalEmployee.hitl.copySecret": "Copiar secreto",
  "digitalEmployee.hitl.copied": "Copiado",

  "digitalEmployee.chart.exportCsv": "Exportar CSV",
  "digitalEmployee.chart.exportPdf": "Exportar PDF",
  "digitalEmployee.chart.noData": "No hay puntos de datos disponibles.",
  "digitalEmployee.chart.rowsCount": "{count} fila(s)",

  "digitalEmployee.schedules.searchPlaceholder": "Buscar programaciones...",
  "digitalEmployee.schedules.newSchedule": "Nueva programación",
  "digitalEmployee.schedules.cancelNew": "Cancelar",
  "digitalEmployee.schedules.refresh": "Actualizar",
  "digitalEmployee.schedules.empty": "Aún no hay tareas programadas.",
  "digitalEmployee.schedules.nameLabel": "Nombre de la programación",
  "digitalEmployee.schedules.namePlaceholder": "p. ej., Informe TAT semanal",
  "digitalEmployee.schedules.templateLabel": "Plantilla",
  "digitalEmployee.schedules.cronLabel":
    "Expresión cron (5 campos, intervalo mín. 5 min)",
  "digitalEmployee.schedules.timezoneLabel": "Zona horaria",
  "digitalEmployee.schedules.proposeBtn": "Proponer programación (HITL)",
  "digitalEmployee.schedules.runNow": "Ejecutar ahora",
  "digitalEmployee.schedules.history": "Historial",
  "digitalEmployee.schedules.hideHistory": "Ocultar historial",
  "digitalEmployee.schedules.pause": "Pausar",
  "digitalEmployee.schedules.resume": "Reanudar",
  "digitalEmployee.schedules.delete": "Eliminar",
  "digitalEmployee.schedules.nextRun": "Próxima ejecución",
  "digitalEmployee.schedules.noRuns": "Aún no hay historial de ejecución.",
  "digitalEmployee.schedules.runTriggered":
    "Ejecución manual completada ({status}).",
  "digitalEmployee.schedules.statusActive": "ACTIVA",
  "digitalEmployee.schedules.statusPaused": "PAUSADA",
  "digitalEmployee.schedules.statusRevoked": "PAUSADA (AUTORIZACIÓN REVOCADA)",

  "digitalEmployee.alerts.refresh": "Actualizar",
  "digitalEmployee.alerts.unreadOnly": "Solo no leídas",
  "digitalEmployee.alerts.markRead": "Marcar como leída",
  "digitalEmployee.alerts.read": "Leída",
  "digitalEmployee.alerts.empty":
    "No hay alertas ni notificaciones de informes.",
  "digitalEmployee.alerts.downloadCsv": "CSV",
  "digitalEmployee.alerts.downloadPdf": "PDF",
  "digitalEmployee.alerts.sseConnected": "Transmisión en vivo activa",
  "digitalEmployee.alerts.ssePolling": "Modo de sondeo (30 s)",

  "digitalEmployee.settings.systemInfo": "Entorno del asistente",
  "digitalEmployee.settings.provider": "Proveedor de LLM",
  "digitalEmployee.settings.privacyMode": "Modo de privacidad",
  "digitalEmployee.settings.roles": "Roles activos de OpenELIS",
  "digitalEmployee.settings.assistant": "Asistente de IA",
  "digitalEmployee.settings.assistantConnected": "Conectado",
  "digitalEmployee.settings.assistantOffline": "Sin conexión",
  "digitalEmployee.settings.adminRuntimeTitle":
    "Información solo para administradores",
  "digitalEmployee.settings.webhooksTitle": "Webhooks externos",
  "digitalEmployee.settings.webhooksNoPermission":
    "La gestión de webhooks requiere permisos de administrador global.",
  "digitalEmployee.settings.webhookName": "Nombre del webhook",
  "digitalEmployee.settings.webhookUrl": "URL HTTPS de destino",
  "digitalEmployee.settings.webhookPropose": "Proponer webhook (HITL)",
  "digitalEmployee.settings.webhookTest": "Enviar prueba",
  "digitalEmployee.settings.webhookDelete": "Eliminar",
  "digitalEmployee.settings.webhookEmpty": "No hay webhooks configurados.",
  "digitalEmployee.settings.webhookTestOk":
    "Entregado (HTTP {status}, {latency} ms)",
  "digitalEmployee.settings.webhookTestFail": "Falló ({error})",
  "digitalEmployee.settings.auditTitle": "Registro de auditoría",
  "digitalEmployee.settings.auditScopeSelf": "Ámbito: registros personales",
  "digitalEmployee.settings.auditScopeGlobal": "Ámbito: global (admin)",
  "digitalEmployee.settings.auditRefresh": "Actualizar",
  "digitalEmployee.settings.auditEmpty": "Aún no hay entradas de auditoría.",
  "digitalEmployee.settings.auditFilterOutcome": "Filtrar por resultado",
  "digitalEmployee.settings.auditAll": "Todos",
  "digitalEmployee.settings.auditAppendOnly":
    "Registro de auditoría inmutable de solo anexado",
};

export default es;
