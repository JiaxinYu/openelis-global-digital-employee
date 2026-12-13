// French (fr) strings for the Digital MT widget. Keys must match the English dictionary
// exactly (enforced by __tests__/localeFollow.test.js).
const fr = {
  "digitalEmployee.title": "Digital MT",
  "digitalEmployee.launcher.ariaLabel": "Ouvrir Digital MT",
  "digitalEmployee.launcher.closeAriaLabel": "Fermer Digital MT",
  "digitalEmployee.launcher.connected": "connecté",
  "digitalEmployee.launcher.offline": "hors ligne",
  "digitalEmployee.launcher.unread": "{count} notifications non lues",
  "digitalEmployee.header.expandWide": "Agrandir la vue (760 px)",
  "digitalEmployee.header.collapseNarrow": "Vue compacte (420 px)",
  "digitalEmployee.header.close": "Fermer",
  "digitalEmployee.header.newChat": "Nouvelle conversation",
  "digitalEmployee.header.fontSize": "Taille du texte",
  "digitalEmployee.header.fontSizeAria": "Choisir la taille du texte",
  "digitalEmployee.fontSize.small": "Petit",
  "digitalEmployee.fontSize.standard": "Standard",
  "digitalEmployee.fontSize.large": "Grand",
  "digitalEmployee.fontSize.xlarge": "Très grand",

  "digitalEmployee.status.online": "En ligne",
  "digitalEmployee.status.offline": "Hors ligne",
  "digitalEmployee.status.privacyLocal": "Local uniquement",
  "digitalEmployee.status.privacyHybrid": "Hybride dev (PHI masquées)",
  "digitalEmployee.offline.title": "Le service Digital MT est hors ligne",
  "digitalEmployee.offline.description":
    "Les flux de travail principaux d'OpenELIS restent opérationnels à 100 %. Réessayez lorsque le service de l'assistant sera disponible.",
  "digitalEmployee.offline.retry": "Réessayer la connexion",

  "digitalEmployee.tabs.chat": "Conversation",
  "digitalEmployee.tabs.schedules": "Planifications",
  "digitalEmployee.tabs.alerts": "Alertes et rapports",
  "digitalEmployee.tabs.settings": "Paramètres et audit",

  "digitalEmployee.chat.placeholder":
    "Demandez des analyses, des planifications, des alertes ou de l'aide pour un formulaire...",
  "digitalEmployee.chat.send": "Envoyer",
  "digitalEmployee.guard.locked":
    "Votre compte est suspendu pour abus de requêtes. La saisie est verrouillée jusqu'à {time}.",
  "digitalEmployee.guard.lockedPlaceholder": "Suspendu - saisie verrouillée",
  "digitalEmployee.rating.question":
    "Comment évaluez-vous la performance globale de Digital MT cette semaine ?",
  "digitalEmployee.rating.starLabel": "{n} étoile(s) sur 3",
  "digitalEmployee.rating.commentLabel": "Commentaire facultatif",
  "digitalEmployee.rating.commentPlaceholder":
    "Commentaire facultatif (500 caractères max.). Ne saisissez pas d'informations sur les patients.",
  "digitalEmployee.rating.submit": "Envoyer",
  "digitalEmployee.rating.skip": "Passer",
  "digitalEmployee.rating.thanks":
    "Merci pour votre avis ! Nous vous le redemanderons la semaine prochaine.",
  "digitalEmployee.rating.skipped":
    "Ignoré. Nous vous le redemanderons la semaine prochaine.",
  "digitalEmployee.rating.pickStars": "Veuillez choisir de 1 à 3 étoiles.",
  "digitalEmployee.rating.error":
    "Impossible d'enregistrer votre note. Veuillez réessayer plus tard.",
  "digitalEmployee.chat.thinking": "Analyse de la demande...",
  "digitalEmployee.chat.welcomeTitle":
    "Comment puis-je aider votre laboratoire aujourd'hui ?",
  "digitalEmployee.chat.welcomeSubtitle":
    "Lancez des analyses en lecture seule, planifiez des rapports et des surveillances, ou prévisualisez un remplissage sécurisé de formulaire (jamais d'envoi automatique).",
  "digitalEmployee.chat.quickPromptsLabel": "Actions rapides",
  "digitalEmployee.chat.prompt.volume":
    "Afficher le volume hebdomadaire du laboratoire",
  "digitalEmployee.chat.prompt.tat": "Analyser le résumé des délais (TAT)",
  "digitalEmployee.chat.prompt.overdue": "Vérifier les examens en retard",
  "digitalEmployee.chat.prompt.schedule":
    "Planifier un rapport TAT hebdomadaire chaque lundi à 08:00",
  "digitalEmployee.chat.prompt.formFill":
    "Remplir les champs du formulaire actuel",
  "digitalEmployee.chat.prompt.todo": "Afficher mon résumé des tâches du jour",
  "digitalEmployee.chat.legacyNotice":
    "Il s'agit d'une page JSP héritée. Le remplissage direct de formulaire n'y est pas disponible, mais les analyses et les requêtes restent entièrement prises en charge.",
  "digitalEmployee.chat.pageContextBadge":
    "Page : {route} ({count} champs remplissables)",
  "digitalEmployee.chat.noAutoSubmitNotice":
    "Politique de sécurité : l'envoi automatique est strictement désactivé. Vérifiez les champs remplis puis cliquez vous-même sur Enregistrer/Envoyer.",
  "digitalEmployee.chat.navigateTo": "Aller à {label}",
  "digitalEmployee.chat.errorGeneric": "Impossible de traiter la demande.",

  "digitalEmployee.hitl.tier1Badge": "Niveau 1 · Remplissage direct",
  "digitalEmployee.hitl.tier2Badge": "Niveau 2 · Confirmation requise",
  "digitalEmployee.hitl.tier3Badge": "Niveau 3 · Double confirmation",
  "digitalEmployee.hitl.noAutoSubmitTag": "Pas d'envoi auto",
  "digitalEmployee.hitl.confirmFormFill": "Appliquer au formulaire",
  "digitalEmployee.hitl.confirmAction": "Confirmer l'action",
  "digitalEmployee.hitl.rejectAction": "Rejeter",
  "digitalEmployee.hitl.undoFill": "Annuler le remplissage",
  "digitalEmployee.hitl.statusPending": "En attente de votre confirmation",
  "digitalEmployee.hitl.statusConfirmed": "Confirmée et exécutée",
  "digitalEmployee.hitl.statusApplied":
    "Appliquée au formulaire (envoi manuel requis)",
  "digitalEmployee.hitl.statusUndone": "Remplissage annulé",
  "digitalEmployee.hitl.statusRejected": "Rejetée",
  "digitalEmployee.hitl.statusExpired": "Expirée",
  "digitalEmployee.hitl.statusFailed": "Échec de l'exécution",
  "digitalEmployee.hitl.colField": "Champ",
  "digitalEmployee.hitl.colChange": "Actuel → Proposé",
  "digitalEmployee.hitl.colStatus": "Statut",
  "digitalEmployee.hitl.ready": "Prêt",
  "digitalEmployee.hitl.skipped": "Ignoré",
  "digitalEmployee.hitl.emptyVal": "(vide)",
  "digitalEmployee.hitl.secretOnceTitle":
    "Secret de signature du webhook (affiché une seule fois)",
  "digitalEmployee.hitl.secretOnceHint":
    "Copiez et conservez dès maintenant ce secret HMAC-SHA256. Il ne pourra plus être récupéré.",
  "digitalEmployee.hitl.copySecret": "Copier le secret",
  "digitalEmployee.hitl.copied": "Copié",

  "digitalEmployee.chart.exportCsv": "Exporter en CSV",
  "digitalEmployee.chart.exportPdf": "Exporter en PDF",
  "digitalEmployee.chart.noData": "Aucun point de données disponible.",
  "digitalEmployee.chart.rowsCount": "{count} ligne(s)",

  "digitalEmployee.schedules.searchPlaceholder":
    "Rechercher des planifications...",
  "digitalEmployee.schedules.newSchedule": "Nouvelle planification",
  "digitalEmployee.schedules.cancelNew": "Annuler",
  "digitalEmployee.schedules.refresh": "Actualiser",
  "digitalEmployee.schedules.empty": "Aucune tâche planifiée pour l'instant.",
  "digitalEmployee.schedules.nameLabel": "Nom de la planification",
  "digitalEmployee.schedules.namePlaceholder":
    "p. ex. Rapport TAT hebdomadaire",
  "digitalEmployee.schedules.templateLabel": "Modèle",
  "digitalEmployee.schedules.cronLabel":
    "Expression cron (5 champs, intervalle min. 5 min)",
  "digitalEmployee.schedules.timezoneLabel": "Fuseau horaire",
  "digitalEmployee.schedules.proposeBtn": "Proposer la planification (HITL)",
  "digitalEmployee.schedules.runNow": "Exécuter maintenant",
  "digitalEmployee.schedules.history": "Historique",
  "digitalEmployee.schedules.hideHistory": "Masquer l'historique",
  "digitalEmployee.schedules.pause": "Suspendre",
  "digitalEmployee.schedules.resume": "Reprendre",
  "digitalEmployee.schedules.delete": "Supprimer",
  "digitalEmployee.schedules.nextRun": "Prochaine exécution",
  "digitalEmployee.schedules.noRuns": "Aucun historique d'exécution.",
  "digitalEmployee.schedules.runTriggered":
    "Exécution manuelle terminée ({status}).",
  "digitalEmployee.schedules.statusActive": "ACTIVE",
  "digitalEmployee.schedules.statusPaused": "SUSPENDUE",
  "digitalEmployee.schedules.statusRevoked":
    "SUSPENDUE (AUTORISATION RÉVOQUÉE)",

  "digitalEmployee.alerts.refresh": "Actualiser",
  "digitalEmployee.alerts.unreadOnly": "Non lues uniquement",
  "digitalEmployee.alerts.markRead": "Marquer comme lu",
  "digitalEmployee.alerts.read": "Lu",
  "digitalEmployee.alerts.empty": "Aucune alerte ni notification de rapport.",
  "digitalEmployee.alerts.downloadCsv": "CSV",
  "digitalEmployee.alerts.downloadPdf": "PDF",
  "digitalEmployee.alerts.sseConnected": "Flux en direct actif",
  "digitalEmployee.alerts.ssePolling": "Mode d'interrogation (30 s)",

  "digitalEmployee.settings.systemInfo": "Environnement de l'assistant",
  "digitalEmployee.settings.provider": "Fournisseur LLM",
  "digitalEmployee.settings.privacyMode": "Mode de confidentialité",
  "digitalEmployee.settings.roles": "Rôles OpenELIS actifs",
  "digitalEmployee.settings.assistant": "Assistant IA",
  "digitalEmployee.settings.assistantConnected": "Connecté",
  "digitalEmployee.settings.assistantOffline": "Hors ligne",
  "digitalEmployee.settings.adminRuntimeTitle":
    "Informations réservées aux administrateurs",
  "digitalEmployee.settings.webhooksTitle": "Webhooks externes",
  "digitalEmployee.settings.webhooksNoPermission":
    "La gestion des webhooks nécessite les droits d'administrateur global.",
  "digitalEmployee.settings.webhookName": "Nom du webhook",
  "digitalEmployee.settings.webhookUrl": "URL HTTPS cible",
  "digitalEmployee.settings.webhookPropose": "Proposer le webhook (HITL)",
  "digitalEmployee.settings.webhookTest": "Envoyer un test",
  "digitalEmployee.settings.webhookDelete": "Supprimer",
  "digitalEmployee.settings.webhookEmpty": "Aucun webhook configuré.",
  "digitalEmployee.settings.webhookTestOk":
    "Livré (HTTP {status}, {latency} ms)",
  "digitalEmployee.settings.webhookTestFail": "Échec ({error})",
  "digitalEmployee.settings.auditTitle": "Journal d'audit",
  "digitalEmployee.settings.auditScopeSelf":
    "Portée : enregistrements personnels",
  "digitalEmployee.settings.auditScopeGlobal": "Portée : globale (admin)",
  "digitalEmployee.settings.auditRefresh": "Actualiser",
  "digitalEmployee.settings.auditEmpty":
    "Aucune entrée d'audit enregistrée pour l'instant.",
  "digitalEmployee.settings.auditFilterOutcome": "Filtrer par résultat",
  "digitalEmployee.settings.auditAll": "Tous",
  "digitalEmployee.settings.auditAppendOnly":
    "Piste d'audit immuable en ajout seul",
};

export default fr;
