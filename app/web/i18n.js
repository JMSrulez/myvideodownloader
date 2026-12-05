const messages = {
  general: ["General", "Général"],
  generalIntro: ["Vimeo, YouTube, X and LinkedIn · MP4 by default","Vimeo, YouTube, X et LinkedIn · MP4 par défaut"],
  videoUrl: ["Video URL","URL vidéo"],
  download: ["Download","Télécharger"],
  youtubeIntro: ["YouTube: MP3 audio, native formats, or channel/playlist.","YouTube: MP3 audio, formats natifs, ou chaîne/playlist."],
  youtubeUrl: ["YouTube URL (video or channel)","URL YouTube (vidéo ou chaîne)"],
  videoCount: ["Number of videos (channel/playlist)","Nombre de vidéos (chaîne/playlist)"],
  analyze: ["Analyze","Analyser"],
  defaultCount: ["10 (default)","10 (défaut)"],
  mode: ["Mode","Mode"],
  mp4: ["MP4 (best quality, forced)","MP4 (meilleure, forcé)"],
  mp3: ["MP3 (audio only)","MP3 (audio seulement)"],
  native: ["Native (choose format)","Natif (choisir format)"],
  nativeFormat: ["Native format","Format natif"],
  selection: ["Selection","Sélection"],
  selectAll: ["Select all","Tout cocher"],
  selectNone: ["Deselect all","Tout décocher"],
  language: ["Language", "Langue"],
  duration: ["Duration: {value}", "Durée : {value}"],
  status: ["Status: {status}", "Statut : {status}"],
  statusWithStage: ["Status: {status} ({stage})", "Statut : {status} ({stage})"],
  queued: ["Queued", "En attente"],
  starting: ["Starting", "Démarrage"],
  running: ["In progress", "En cours"],
  downloading: ["Downloading", "Téléchargement"],
  postprocess: ["Processing file", "Traitement du fichier"],
  finished: ["Finished", "Terminé"],
  failed: ["Failed", "Échec"],
  expired: ["Expired", "Expiré"],
  downloadFile: ["Download: {filename}", "Télécharger : {filename}"],
  selected: ["Selected ({count})", "Sélectionné ({count})"],
  listingChannel: ["Channel/playlist detected — listing up to {count} videos…", "Chaîne/playlist détectée — listage ({count} vidéos)…"],
  listing: ["Listing videos…", "Listage en cours…"],
  emptyList: ["No videos found. Try a higher limit.", "Aucune vidéo trouvée. Essaie une limite plus élevée."],
  listReady: ["List ready ({count}).", "Liste prête ({count})."],
  analyzing: ["Analyzing…", "Analyse…"],
  ready: ["Analysis complete.", "Analyse terminée."],
  invalidResponse: ["Invalid server response (not JSON).", "Réponse serveur invalide (non-JSON)."],
  downloadFailed: ["Download failed.", "Échec du téléchargement."],
  downloadError: ["Download failed: {detail}", "Échec du téléchargement : {detail}"],
  requestError: ["Request failed: {detail}", "La requête a échoué : {detail}"],
  nativeSingle: ["Native mode is only available for a single video, not a channel or playlist.", "Le mode natif est disponible uniquement pour une vidéo, pas pour une chaîne ou une playlist."],
  unsupportedUrl: ["Unsupported URL.", "URL non prise en charge."],
  supportedSites: ["Only Vimeo, YouTube, X and LinkedIn URLs are supported.", "Seules les URL Vimeo, YouTube, X et LinkedIn sont prises en charge."],
  serverError: ["Internal server error.", "Erreur interne du serveur."],
  jobNotFound: ["Download job not found.", "Téléchargement introuvable."],
  missingNativeFormat: ["Choose a native format.", "Choisis un format natif."],
};

const messageValues = new WeakMap();
const languageStorageKey = 'stream-ripper-language';

function translate(key, values = {}) {
  const template = messages[key]?.[document.documentElement.lang === 'fr' ? 1 : 0] ?? key;
  return template.replace(/\{(\w+)\}/g, (placeholder, name) => values[name] ?? placeholder);
}

function renderMessage(element) {
  const values = messageValues.get(element) ?? {};
  const translatedValues = element.dataset.i18n === 'status' || element.dataset.i18n === 'statusWithStage'
    ? { status: translate(values.status), stage: translate(values.stage ?? values.status) }
    : values;
  element.textContent = translate(element.dataset.i18n, translatedValues);
}

function setMessage(element, key, values) {
  element.dataset.i18n = key;
  messageValues.set(element, values);
  renderMessage(element);
}

function clearMessage(element) {
  delete element.dataset.i18n;
  messageValues.delete(element);
  element.textContent = '';
}

function initLanguage() {
  const buttons = document.querySelectorAll('[data-language]');

  function applyLanguage(language) {
    document.documentElement.lang = language;
    document.querySelectorAll('[data-i18n]').forEach(renderMessage);
    document.querySelectorAll('[data-i18n-label]').forEach((element) => {
      element.setAttribute('aria-label', translate(element.dataset.i18nLabel));
    });
    buttons.forEach((button) => {
      button.setAttribute('aria-pressed', String(button.dataset.language === language));
    });
  }

  let preference;
  try {
    preference = localStorage.getItem(languageStorageKey);
  } catch {
    preference = null;
  }
  const browserLanguage = navigator.language.toLowerCase().split('-')[0];
  applyLanguage(preference === 'fr' || preference === 'en' ? preference : browserLanguage === 'fr' ? 'fr' : 'en');

  buttons.forEach((button) => {
    button.addEventListener('click', () => {
      const language = button.dataset.language;
      applyLanguage(language);
      try {
        localStorage.setItem(languageStorageKey, language);
      } catch {
        return;
      }
    });
  });
}
