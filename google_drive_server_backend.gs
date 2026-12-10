/**
 * =========================================================================
 * SpotiLinux — Backend Serverless para Google Drive (Google Apps Script)
 * =========================================================================
 * Este script convierte la carpeta compartida de Google Drive:
 * https://drive.google.com/drive/folders/1EE6aiD_NRvUMf8yyXHAvF2Z3RUCjEpTT
 * en una API REST de servidor completa para SpotiLinux.
 *
 * CÓMO DESPLEGAR EN 1 MINUTO (Opcional pero recomendado para hosting 100% en tu Drive):
 * 1. Ve a https://script.google.com y haz clic en "Nuevo proyecto".
 * 2. Pega todo el código de este archivo.
 * 3. Haz clic en "Implementar" -> "Nueva implementación".
 * 4. Tipo: "Aplicación web".
 * 5. Ejecutar como: "Yo (tu cuenta de Google)".
 * 6. Quién tiene acceso: "Cualquier usuario" (Anyone).
 * 7. Copia la URL de la aplicación web generada (ej. https://script.google.com/macros/s/.../exec).
 * 8. Puedes usarla como endpoint directo o SpotiLinux sincronizará automáticamente con el ID de carpeta.
 */

var ROOT_FOLDER_ID = "1EE6aiD_NRvUMf8yyXHAvF2Z3RUCjEpTT";
var MUSICA_FOLDER_ID = "1HeT9OPYwMUGYi4CVYLpHc4sJMIYmmJ9T";
var VIDEOS_FOLDER_ID = "1tKyv8TEFVGP0f-r8ohMeDj5lz3OC-bsa";
var DB_FILENAME = "spotilinux_database.json";
var ADMIN_EMAILS = ["jr.lister.2005@gmail.com"];

function isAdminEmail(email) {
  var norm = String(email || "").toLowerCase().trim();
  return ADMIN_EMAILS.indexOf(norm) !== -1;
}

function verifyAdminAuth(dbObj, email, passwordHash) {
  var norm = String(email || "").toLowerCase().trim();
  if (!isAdminEmail(norm)) return false;
  var acc = dbObj && dbObj.accounts && dbObj.accounts[norm];
  if (!acc) return false;
  var storedHash = String(acc.password_hash || acc.passwordHash || "").trim();
  if (!storedHash) return true;
  return String(passwordHash || "").trim() === storedHash;
}

function doGet(e) {
  var action = (e && e.parameter && e.parameter.action) || "get_db";
  var folderId = (e && e.parameter && e.parameter.folder_id) || ROOT_FOLDER_ID;

  try {
    var folder = DriveApp.getFolderById(folderId);

    if (action === "list_music") {
      var mFolder = null;
      try {
        mFolder = DriveApp.getFolderById(MUSICA_FOLDER_ID);
      } catch (_e) {}
      if (!mFolder) {
        var mf = folder.getFoldersByName("Música");
        if (!mf.hasNext()) mf = folder.getFoldersByName("Musica");
        mFolder = mf.hasNext() ? mf.next() : folder;
      }
      var files = mFolder.getFiles();
      var list = [];
      while (files.hasNext()) {
        var f = files.next();
        var mime = f.getMimeType();
        var name = f.getName();
        if (mime.indexOf("audio/") !== -1 || name.match(/\.(mp3|flac|wav|m4a|ogg|opus)$/i)) {
          list.push({
            id: f.getId(),
            name: name,
            size: f.getSize(),
            download_url: "https://drive.google.com/uc?export=download&id=" + f.getId()
          });
        }
      }
      return jsonResponse({ status: "ok", count: list.length, files: list });
    }

    if (action === "list_videos") {
      var vFolder = null;
      try {
        vFolder = DriveApp.getFolderById(VIDEOS_FOLDER_ID);
      } catch (_e) {}
      if (!vFolder) {
        var vf = folder.getFoldersByName("videos");
        if (!vf.hasNext()) vf = folder.getFoldersByName("Videos");
        vFolder = vf.hasNext() ? vf.next() : folder;
      }
      var vFiles = vFolder.getFiles();
      var vList = [];
      while (vFiles.hasNext()) {
        var vfObj = vFiles.next();
        var vMime = vfObj.getMimeType();
        var vName = vfObj.getName();
        if (vMime.indexOf("video/") !== -1 || vName.match(/\.(mp4|webm|mkv|avi|mov)$/i)) {
          vList.push({
            id: vfObj.getId(),
            name: vName,
            size: vfObj.getSize(),
            download_url: "https://drive.google.com/uc?export=download&id=" + vfObj.getId()
          });
        }
      }
      return jsonResponse({ status: "ok", count: vList.length, files: vList });
    }

    if (action === "list_images") {
      var iFolder = null;
      var ifolders = folder.getFoldersByName("imagenes");
      if (!ifolders.hasNext()) ifolders = folder.getFoldersByName("imágenes");
      if (!ifolders.hasNext()) ifolders = folder.getFoldersByName("images");
      iFolder = ifolders.hasNext() ? ifolders.next() : folder;
      var iFiles = iFolder.getFiles();
      var iList = [];
      while (iFiles.hasNext()) {
        var ifObj = iFiles.next();
        var iMime = ifObj.getMimeType();
        var iName = ifObj.getName();
        if (iMime.indexOf("image/") !== -1 || iName.match(/\.(png|jpg|jpeg|webp|gif)$/i)) {
          iList.push({
            id: ifObj.getId(),
            name: iName,
            size: ifObj.getSize(),
            download_url: "https://drive.google.com/uc?export=download&id=" + ifObj.getId(),
            view_url: "https://drive.usercontent.google.com/download?id=" + ifObj.getId() + "&export=download&confirm=t"
          });
        }
      }
      return jsonResponse({ status: "ok", count: iList.length, files: iList });
    }

    if (action === "get_temp_session" || action === "get_playback_session") {
      var emailParam = String(e && e.parameter && e.parameter.email || "").toLowerCase().trim();
      var sessionFileName = emailParam ? ("maomao_temp_session_" + Utilities.computeDigest(Utilities.DigestAlgorithm.MD5, emailParam).map(function(b){return (b<0?b+256:b).toString(16)}).join("") + ".json") : "maomao_temp_session.json";
      var sessionFiles = folder.getFilesByName(sessionFileName);
      if (!sessionFiles.hasNext() && emailParam) {
        sessionFiles = folder.getFilesByName("maomao_temp_session.json");
      }
      if (sessionFiles.hasNext()) {
        var sFile = sessionFiles.next();
        var sContent = sFile.getBlob().getDataAsString("UTF-8");
        try {
          var sData = JSON.parse(sContent);
          if (sData.expiresAtMs && sData.expiresAtMs < new Date().getTime()) {
            try { sFile.setTrashed(true); } catch(_delErr){}
            return jsonResponse({ status: "expired" });
          }
          return ContentService.createTextOutput(sContent).setMimeType(ContentService.MimeType.JSON);
        } catch(_parseErr) {}
      }
      if (action === "get_playback_session" && emailParam) {
        var dbFiles = folder.getFilesByName(DB_FILENAME);
        if (dbFiles.hasNext()) {
          try {
            var dbObj = JSON.parse(dbFiles.next().getBlob().getDataAsString("UTF-8"));
            var acc = dbObj && dbObj.accounts && dbObj.accounts[emailParam];
            if (acc && acc.playback_session) {
              return jsonResponse({ status: "ok", playback_session: acc.playback_session });
            }
          } catch (_dbErr) {}
        }
      }
      return jsonResponse({ status: "not_found" });
    }

    // Por defecto: descargar la base de datos de cuentas y playlists
    var files = folder.getFilesByName(DB_FILENAME);
    if (!files.hasNext()) {
      files = folder.getFilesByName("spotilinux_cloud_playlists.json");
    }
    if (files.hasNext()) {
      var file = files.next();
      var content = file.getBlob().getDataAsString("UTF-8");
      return ContentService.createTextOutput(content).setMimeType(ContentService.MimeType.JSON);
    }

    return jsonResponse({
      app: "SpotiLinux",
      version: "2.0.0",
      root_folder_id: folderId,
      accounts: {},
      drive_catalog: []
    });
  } catch (err) {
    return jsonResponse({ error: err.toString() });
  }
}

function doPost(e) {
  try {
    var data = JSON.parse(e.postData.contents);
    var folderId = data.folder_id || data.root_folder_id || ROOT_FOLDER_ID;
    var folder = DriveApp.getFolderById(folderId);

    // 1. Acción: Subir archivo multimedia (Audio o Video) directamente sin OAuth
    if (data.action === "upload_file") {
      var targetFolderId = data.folder_type === "video" ? VIDEOS_FOLDER_ID : MUSICA_FOLDER_ID;
      if (data.folder_id) targetFolderId = data.folder_id;

      var targetFolder = DriveApp.getFolderById(targetFolderId);
      var filename = String(data.filename || "unnamed_media").trim();
      var mimeType = data.mime_type || (data.folder_type === "video" ? "video/mp4" : "audio/mpeg");

      // Evitar duplicados innecesarios si ya existe
      var existing = targetFolder.getFilesByName(filename);
      if (existing.hasNext()) {
        var existingFile = existing.next();
        return jsonResponse({
          status: "ok",
          action: "existing",
          file_id: existingFile.getId(),
          name: existingFile.getName(),
          size: existingFile.getSize(),
          download_url: "https://drive.google.com/uc?export=download&id=" + existingFile.getId()
        });
      }

      var decodedBytes = Utilities.base64Decode(data.file_data);
      var blob = Utilities.newBlob(decodedBytes, mimeType, filename);
      var createdFile = targetFolder.createFile(blob);
      try {
        createdFile.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
      } catch (_shareErr) {}

      return jsonResponse({
        status: "ok",
        action: "created",
        file_id: createdFile.getId(),
        name: createdFile.getName(),
        size: createdFile.getSize(),
        download_url: "https://drive.google.com/uc?export=download&id=" + createdFile.getId()
      });
    }

    var lock = LockService.getScriptLock();
    lock.waitLock(15000);
    try {
      // 2. Acción: Guardar o combinar base de datos completa
      if (data.action === "sync_db" || data.accounts) {
        var dbPayload = data.db || data;
        var files = folder.getFilesByName(DB_FILENAME);
        var file = null;
        var existingDb = { accounts: {}, drive_catalog: [] };

        if (files.hasNext()) {
          file = files.next();
          try {
            existingDb = JSON.parse(file.getBlob().getDataAsString("UTF-8")) || {};
          } catch (_e) {}
        } else {
          file = folder.createFile(DB_FILENAME, "{}", MimeType.PLAIN_TEXT);
        }

        // Combinar cuentas preservando campos críticos
        var incomingAccounts = dbPayload.accounts || {};
        var baseAccounts = existingDb.accounts || {};
        for (var accKey in incomingAccounts) {
          var incAcc = incomingAccounts[accKey] || {};
          var prevAcc = baseAccounts[accKey] || {};
          baseAccounts[accKey] = mergeAccountOnServer(prevAcc, incAcc);
        }
        existingDb.accounts = baseAccounts;
        if (dbPayload.track_video_map && typeof dbPayload.track_video_map === "object") {
          existingDb.track_video_map = existingDb.track_video_map || {};
          for (var vk in dbPayload.track_video_map) {
            existingDb.track_video_map[vk] = dbPayload.track_video_map[vk];
          }
        }
        if (Array.isArray(dbPayload.deleted_gdrive_ids)) {
          var delSet = {};
          (existingDb.deleted_gdrive_ids || []).forEach(function(id) { delSet[id] = true; });
          dbPayload.deleted_gdrive_ids.forEach(function(id) { delSet[id] = true; });
          existingDb.deleted_gdrive_ids = Object.keys(delSet);
        }
        if (Array.isArray(dbPayload.global_cloud_playlists)) {
          existingDb.global_cloud_playlists = dbPayload.global_cloud_playlists;
        }
        existingDb.updated_at = new Date().getTime();
        existingDb.root_folder_id = folderId;

        file.setContent(JSON.stringify(existingDb, null, 2));
        return jsonResponse({ status: "ok", message: "Base de datos actualizada con éxito en Google Drive" });
      }

      // 3. Acción: Guardar cuenta individual con merge seguro
      if (data.action === "save_account") {
        var email = String(data.email || (data.account && data.account.email) || "").toLowerCase().trim();
        var files = folder.getFilesByName(DB_FILENAME);
        var file = files.hasNext() ? files.next() : folder.createFile(DB_FILENAME, "{}", MimeType.PLAIN_TEXT);
        var currentDb = { accounts: {} };
        try {
          currentDb = JSON.parse(file.getBlob().getDataAsString("UTF-8")) || { accounts: {} };
        } catch (_e) {}

        if (!currentDb.accounts) currentDb.accounts = {};
        var prevAccount = currentDb.accounts[email] || {};
        currentDb.accounts[email] = mergeAccountOnServer(prevAccount, data.account || {});
        currentDb.updated_at = new Date().getTime();

        file.setContent(JSON.stringify(currentDb, null, 2));
        return jsonResponse({ status: "ok", email: email });
      }

      // 4. Acción: Guardar archivo temporal de reproducción (Continuar en otro dispositivo)
      if (data.action === "save_temp_session") {
        var emailParam = String(data.email || "").toLowerCase().trim();
        var sessionFileName = emailParam ? ("maomao_temp_session_" + Utilities.computeDigest(Utilities.DigestAlgorithm.MD5, emailParam).map(function(b){return (b<0?b+256:b).toString(16)}).join("") + ".json") : "maomao_temp_session.json";
        var sessionFiles = folder.getFilesByName(sessionFileName);
        var sFile = sessionFiles.hasNext() ? sessionFiles.next() : folder.createFile(sessionFileName, "{}", MimeType.PLAIN_TEXT);
        sFile.setContent(JSON.stringify(data.session || data, null, 2));
        return jsonResponse({ status: "ok", action: "saved", filename: sessionFileName });
      }

      // 5. Acción: Eliminar archivo temporal de reproducción
      if (data.action === "delete_temp_session") {
        var emailParam = String(data.email || "").toLowerCase().trim();
        var sessionFileName = emailParam ? ("maomao_temp_session_" + Utilities.computeDigest(Utilities.DigestAlgorithm.MD5, emailParam).map(function(b){return (b<0?b+256:b).toString(16)}).join("") + ".json") : "maomao_temp_session.json";
        var sessionFiles = folder.getFilesByName(sessionFileName);
        while (sessionFiles.hasNext()) {
          var sf = sessionFiles.next();
          try { sf.setTrashed(true); } catch(_e){}
        }
        return jsonResponse({ status: "ok", action: "deleted" });
      }

      // 6. Acciones de Administración (protegidas por correo y password_hash del Admin)
      if (String(data.action || "").indexOf("admin_") === 0) {
        var dbFilesAdm = folder.getFilesByName(DB_FILENAME);
        var dbFileAdm = dbFilesAdm.hasNext() ? dbFilesAdm.next() : folder.createFile(DB_FILENAME, "{}", MimeType.PLAIN_TEXT);
        var admDb = { accounts: {}, drive_catalog: [], track_video_map: {}, deleted_gdrive_ids: [], global_cloud_playlists: [] };
        try {
          admDb = JSON.parse(dbFileAdm.getBlob().getDataAsString("UTF-8")) || admDb;
        } catch (_e) {}
        if (!admDb.accounts) admDb.accounts = {};
        if (!admDb.track_video_map) admDb.track_video_map = {};
        if (!Array.isArray(admDb.deleted_gdrive_ids)) admDb.deleted_gdrive_ids = [];
        if (!Array.isArray(admDb.global_cloud_playlists)) admDb.global_cloud_playlists = [];

        var adminEmail = String(data.admin_email || "").toLowerCase().trim();
        var adminHash = String(data.admin_password_hash || "").trim();
        if (!verifyAdminAuth(admDb, adminEmail, adminHash)) {
          return jsonResponse({ status: "error", error: "Acceso denegado: credenciales de administrador inválidas." });
        }

        if (data.action === "admin_reset_or_promote") {
          var prevAdmin = admDb.accounts[adminEmail] || {};
          var preservedHash = adminHash || prevAdmin.password_hash || prevAdmin.passwordHash || "";
          delete admDb.accounts[adminEmail];
          admDb.accounts[adminEmail] = {
            username: String(data.username || "Lister (Admin)"),
            email: adminEmail,
            password_hash: preservedHash,
            role: "admin",
            is_admin: true,
            playlists: [],
            liked_ids: [],
            drive_tracks: [],
            created_at: new Date().getTime() / 1000,
            updated_at: new Date().getTime() / 1000
          };
          admDb.updated_at = new Date().getTime();
          dbFileAdm.setContent(JSON.stringify(admDb, null, 2));
          return jsonResponse({ status: "ok", account: admDb.accounts[adminEmail] });
        }

        if (data.action === "admin_delete_account") {
          var targetEmail = String(data.target_email || "").toLowerCase().trim();
          if (!targetEmail || targetEmail === adminEmail) {
            return jsonResponse({ status: "error", error: "No se puede eliminar la cuenta de administrador activa." });
          }
          delete admDb.accounts[targetEmail];
          admDb.updated_at = new Date().getTime();
          dbFileAdm.setContent(JSON.stringify(admDb, null, 2));
          return jsonResponse({ status: "ok", deleted_email: targetEmail });
        }

        if (data.action === "admin_delete_track") {
          var trackId = String(data.track_id || "").trim();
          var fileId = String(data.file_id || (trackId.indexOf("gd_") === 0 ? trackId.substring(3) : trackId)).trim();
          if (fileId) {
            try { DriveApp.getFileById(fileId).setTrashed(true); } catch (_trErr) {}
          }
          var videoIdToTrash = String(data.video_drive_id || "").trim();
          if (data.delete_video && videoIdToTrash) {
            try { DriveApp.getFileById(videoIdToTrash).setTrashed(true); } catch (_trvErr) {}
          }
          var canonicalId = fileId ? ("gd_" + fileId) : trackId;
          if (canonicalId && admDb.deleted_gdrive_ids.indexOf(canonicalId) === -1) {
            admDb.deleted_gdrive_ids.push(canonicalId);
          }
          if (fileId && admDb.deleted_gdrive_ids.indexOf(fileId) === -1) {
            admDb.deleted_gdrive_ids.push(fileId);
          }
          if (canonicalId && admDb.track_video_map[canonicalId]) {
            delete admDb.track_video_map[canonicalId];
          }
          for (var accKeyDel in admDb.accounts) {
            var aObj = admDb.accounts[accKeyDel];
            if (!aObj) continue;
            if (Array.isArray(aObj.playlists)) {
              aObj.playlists.forEach(function(pl) {
                if (Array.isArray(pl.track_ids)) {
                  pl.track_ids = pl.track_ids.filter(function(id) { return id !== canonicalId && id !== fileId; });
                }
              });
            }
            if (Array.isArray(aObj.liked_ids)) {
              aObj.liked_ids = aObj.liked_ids.filter(function(id) { return id !== canonicalId && id !== fileId; });
            }
            if (Array.isArray(aObj.drive_tracks)) {
              aObj.drive_tracks = aObj.drive_tracks.filter(function(t) { return (t && t.id !== canonicalId && t.driveId !== fileId); });
            }
          }
          admDb.updated_at = new Date().getTime();
          dbFileAdm.setContent(JSON.stringify(admDb, null, 2));
          return jsonResponse({ status: "ok", deleted_track_id: canonicalId });
        }

        if (data.action === "admin_set_track_video") {
          var tId = String(data.track_id || "").trim();
          if (!tId) return jsonResponse({ status: "error", error: "track_id requerido" });
          var oldMapping = admDb.track_video_map[tId] || {};
          if (data.trash_previous_video && oldMapping.video_drive_id && oldMapping.video_drive_id !== data.video_drive_id) {
            try { DriveApp.getFileById(oldMapping.video_drive_id).setTrashed(true); } catch (_vErr) {}
          }
          admDb.track_video_map[tId] = {
            video_drive_id: String(data.video_drive_id || ""),
            video_name: String(data.video_name || ""),
            status: String(data.status || (data.video_drive_id ? "verified" : "none")),
            updated_at: new Date().getTime() / 1000,
            updated_by: adminEmail
          };
          admDb.updated_at = new Date().getTime();
          dbFileAdm.setContent(JSON.stringify(admDb, null, 2));
          return jsonResponse({ status: "ok", track_id: tId, mapping: admDb.track_video_map[tId] });
        }

        if (data.action === "admin_publish_cloud_playlist") {
          var plObj = data.playlist;
          if (!plObj || !plObj.id) return jsonResponse({ status: "error", error: "playlist inválida" });
          plObj.is_cloud = true;
          plObj.isCloud = true;
          var replaced = false;
          for (var pi = 0; pi < admDb.global_cloud_playlists.length; pi++) {
            if (admDb.global_cloud_playlists[pi].id === plObj.id) {
              admDb.global_cloud_playlists[pi] = plObj;
              replaced = true;
              break;
            }
          }
          if (!replaced) admDb.global_cloud_playlists.push(plObj);
          for (var accKeyPub in admDb.accounts) {
            if (accKeyPub === "global_playback_session") continue;
            var targetAcc = admDb.accounts[accKeyPub];
            if (!targetAcc) continue;
            if (!Array.isArray(targetAcc.playlists)) targetAcc.playlists = [];
            var foundInAcc = false;
            for (var ai = 0; ai < targetAcc.playlists.length; ai++) {
              if (targetAcc.playlists[ai].id === plObj.id) {
                targetAcc.playlists[ai] = plObj;
                foundInAcc = true;
                break;
              }
            }
            if (!foundInAcc) targetAcc.playlists.push(plObj);
          }
          admDb.updated_at = new Date().getTime();
          dbFileAdm.setContent(JSON.stringify(admDb, null, 2));
          return jsonResponse({ status: "ok", playlist: plObj });
        }
      }
    } finally {
      try { lock.releaseLock(); } catch (_lockErr) {}
    }

    return jsonResponse({ error: "Acción no reconocida" });
  } catch (err) {
    return jsonResponse({ error: err.toString() });
  }
}

function normalizeTsSec(v) {
  var n = Number(v || 0);
  if (!isFinite(n) || n <= 0) return 0;
  return n > 1e11 ? (n / 1000.0) : n;
}

function mergeAccountOnServer(prevAcc, incAcc) {
  prevAcc = prevAcc || {};
  incAcc = incAcc || {};
  var prevTs = normalizeTsSec(prevAcc.updated_at || prevAcc.updatedAt);
  var incTs = normalizeTsSec(incAcc.updated_at || incAcc.updatedAt);
  var incIsStale = (prevTs > 0 && incTs > 0 && incTs < prevTs);

  var merged = {};
  for (var k in prevAcc) merged[k] = prevAcc[k];
  if (!incIsStale) {
    for (var k2 in incAcc) {
      if (incAcc[k2] !== undefined && incAcc[k2] !== null) {
        merged[k2] = incAcc[k2];
      }
    }
  }
  merged.password_hash = incAcc.password_hash || incAcc.passwordHash || prevAcc.password_hash || prevAcc.passwordHash || "";
  merged.recovery_key = incAcc.recovery_key || incAcc.recoveryKey || prevAcc.recovery_key || prevAcc.recoveryKey || "";

  // Combinar playlists de forma no destructiva si la copia entrante es más antigua que la del servidor
  var prevPls = Array.isArray(prevAcc.playlists) ? prevAcc.playlists : [];
  var incPls = Array.isArray(incAcc.playlists) ? incAcc.playlists : [];
  if (incIsStale && prevPls.length > 0) {
    merged.playlists = prevPls;
  } else if (incPls.length === 0 && prevPls.length > 0) {
    merged.playlists = prevPls;
  } else if (prevPls.length > 0 && incPls.length > 0) {
    // Asegurar que no se pierdan playlists existentes si incPls viene incompleto
    var byId = {};
    var outPls = [];
    incPls.forEach(function(p) {
      if (!p || typeof p !== "object") return;
      var pid = String(p.id || p.name || "");
      byId[pid] = p;
      outPls.push(p);
    });
    prevPls.forEach(function(pp) {
      if (!pp || typeof pp !== "object") return;
      var pid = String(pp.id || pp.name || "");
      if (!byId[pid]) {
        byId[pid] = pp;
        outPls.push(pp);
      }
    });
    merged.playlists = outPls;
  }

  if (!Array.isArray(incAcc.liked_ids) && !Array.isArray(incAcc.likedIds) && Array.isArray(prevAcc.liked_ids)) {
    merged.liked_ids = prevAcc.liked_ids;
  }
  if (!Array.isArray(incAcc.drive_tracks) && Array.isArray(prevAcc.drive_tracks)) {
    merged.drive_tracks = prevAcc.drive_tracks;
  }
  return merged;
}

function jsonResponse(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
