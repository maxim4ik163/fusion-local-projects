# LocalProjects - local (offline) project manager for Fusion 360.
#
# Fusion's built-in project model is hub/cloud based and is effectively unusable
# offline. This add-in replaces that workflow with a plain folder on disk:
#   * project root is configurable (settings.json / palette)
#   * recursive scan of folders and .f3d files
#   * open .f3d into Fusion, create new designs, save current design as .f3d
#   * optional STL export next to the F3D (FDM workflow)
#   * optional STEP (.stp) export next to the F3D (CAD exchange)
#   * Ctrl+S is intercepted: the cloud save is cancelled and the document is
#     exported to its local .f3d path instead
#
# It never touches the Data/hub API (that blocks for minutes when offline).

import adsk.core
import adsk.fusion

import json
import os
import re
import subprocess
import threading
import time
import traceback
import zipfile

ADDIN_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_PATH = os.path.join(ADDIN_DIR, 'settings.json')
LOG_PATH = os.path.join(ADDIN_DIR, 'LocalProjects.log')

PALETTE_ID = 'LocalProjectsPalette'
CMD_ID = 'OpenCode_LocalProjects_Open'
CMD_NAME = 'Local Projects'
PANEL_ID = 'SolidScriptsAddinsPanel'
PANEL_ID_LOCAL = 'OpenCodeLocalProjectsPanelEnd'
PANEL_ID_LOCAL_LEGACY = 'OpenCodeLocalProjectsPanel'
PANEL_ID_UTIL = 'OpenCodeLocalProjectsPanelUtilities'
WORKSPACE_ID = 'FusionSolidEnvironment'
ICON_FOLDER = os.path.join(ADDIN_DIR, 'icons') + os.sep

DEFAULT_ROOT = 'projects'
ATTR_GROUP = 'OpenCodeLocalProjects'
ATTR_PATH = 'localPath'
HOTKEY_EVENT = 'LocalProjectsSaveHotkey'
HOTKEY_ID = 0x4C50

DEFAULTS = {
    'projects_root': DEFAULT_ROOT,
    'auto_stl_on_save': True,
    'auto_step_on_save': False,
    'take_over_save': True,
    'open_palette_on_startup': True,
    'start_with_local_design': True,
    'max_scan_depth': 6,
    'show_empty_folders': False,
    'expand_first_level': True,
    'ui_language': 'en',
}

I18N = {
    'en': {
        'saved': 'Saved: {path}',
        'saved_extra': 'Saved: {path} (+{extra})',
        'saved_err': 'Saved: {path} [export failed: {err}]',
        'fork_done': 'Fork: {name}',
        'backup_done': 'Backup: {name} ({count} files)',
        'folder_created': 'Folder created: {path}',
        'project_created': 'Created: {path}',
        'opened': 'Opened: {name}',
        'root_set': 'Projects folder: {path}',
        'native_prompt': 'Choose a .f3d file in the Fusion dialog',
        'no_active_doc': 'No active document',
        'save_first': 'Save the project as .f3d first, then fork',
        'choose_folder': 'Choose a project folder',
        'not_root': 'Choose a project folder, not the projects root',
        'name_required': 'Enter a name',
        'folder_name_required': 'Enter a folder name',
        'already_exists': 'Already exists: {path}',
        'file_not_found': 'File not found: {path}',
        'not_design': 'Not a Fusion design document',
        'no_bodies': 'The model has no bodies',
        'unknown_action': 'Unknown action: {name}',
        'empty_path': 'Empty path',
        'file_exists': 'File already exists: {path}',
        'choose_file_name': 'Enter a file name',
        'save_local_command_missing': 'Save Local command not found',
        'linking': 'Linking: {path}',
        'linked': 'Linked: {path}',
        'save_as_first': 'Save the project with Save as… first',
    },
    'ru': {
        'saved': 'Сохранено: {path}',
        'saved_extra': 'Сохранено: {path} (+{extra})',
        'saved_err': 'Сохранено: {path} [ошибка экспорта: {err}]',
        'fork_done': 'Форк: {name}',
        'backup_done': 'Бэкап: {name} ({count} файлов)',
        'folder_created': 'Папка создана: {path}',
        'project_created': 'Создан: {path}',
        'opened': 'Открыт: {name}',
        'root_set': 'Папка проектов: {path}',
        'native_prompt': 'Выберите файл .f3d в диалоге Fusion',
        'no_active_doc': 'Нет активного документа',
        'save_first': 'Сначала сохраните проект в .f3d, потом делайте форк',
        'choose_folder': 'Выберите папку проекта',
        'not_root': 'Выберите папку проекта, а не корень',
        'name_required': 'Укажите имя',
        'folder_name_required': 'Укажите имя папки',
        'already_exists': 'Уже существует: {path}',
        'file_not_found': 'Файл не найден: {path}',
        'not_design': 'Документ не является дизайном Fusion',
        'no_bodies': 'В модели нет тел',
        'unknown_action': 'Неизвестное действие: {name}',
        'empty_path': 'Пустой путь',
        'file_exists': 'Файл уже существует: {path}',
        'choose_file_name': 'Укажите имя файла',
        'save_local_command_missing': 'Команда Save Local не найдена',
        'linking': 'Привязка: {path}',
        'linked': 'Привязано: {path}',
        'save_as_first': 'Сначала сохраните проект кнопкой «Сохранить как…»',
    },
}

_state = {
    'app': None,
    'palette': None,
    'settings': dict(DEFAULTS),
    'handlers': [],
    'cmd_def': None,
    'last_status': '',
    'native_save_pending': False,
    'native_save_ts': 0.0,
    'native_target': None,
    'html_handler': None,
    'cmd_handler': None,
    'palette_closed_handler': None,
    'panel_ready': False,
    'hotkey_stop': False,
    'hotkey_thread': None,
    'hotkey_event': None,
}


# --------------------------------------------------------------------------
# logging / settings

def _log(msg):
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 2 * 1024 * 1024:
            os.replace(LOG_PATH, LOG_PATH + '.old')
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write('[%s] %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg))
    except Exception:
        pass


def _load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, 'r', encoding='utf-8') as f:
            s.update(json.load(f) or {})
    except Exception:
        pass
    return s


def _save_settings():
    try:
        tmp = SETTINGS_PATH + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(_state['settings'], f, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_PATH)
    except Exception:
        _log('settings save failed:\n' + traceback.format_exc())


# --------------------------------------------------------------------------
# language

def _lang():
    lang = str(_state['settings'].get('ui_language') or 'en').lower()
    return lang if lang in I18N else 'en'


def _t(key, **kwargs):
    table = I18N.get(_lang()) or I18N['en']
    text = table.get(key) or I18N['en'].get(key) or key
    try:
        return text.format(**kwargs)
    except Exception:
        return text


# --------------------------------------------------------------------------
# paths (portable-aware)

def _is_abs(path):
    path = str(path or '')
    return os.path.isabs(path) or bool(re.match(r'^[A-Za-z]:[\\/]', path))


def _portable_root():
    env = os.environ.get('FUSION_PORTABLE_ROOT') \
        or os.environ.get('FUSION_PORTABLE_ROOT_RESOLVED')
    if env and os.path.isdir(env):
        return os.path.abspath(env)
    path = ADDIN_DIR
    for _ in range(12):
        if os.path.isdir(os.path.join(path, 'PortableData')):
            return os.path.abspath(path)
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return None


def _resolve_path(path, base=None):
    path = os.path.expanduser(str(path or '').strip())
    if _is_abs(path):
        return os.path.abspath(path)
    base = base or _portable_root() or ADDIN_DIR
    return os.path.abspath(os.path.join(base, path))


def _projects_root():
    raw = _state['settings'].get('projects_root') or '.'
    return _resolve_path(raw, _portable_root() or ADDIN_DIR)


def _store_root(raw):
    raw = str(raw or '').strip()
    if not raw:
        raise RuntimeError(_t('empty_path'))
    abs_path = _resolve_path(raw)
    portable = _portable_root()
    if portable:
        try:
            rel = os.path.relpath(abs_path, portable)
            if not rel.startswith('..'):
                return rel.replace('\\', '/')
        except Exception:
            pass
    return abs_path


def _path_for_storage(path):
    """Store paths relative to the projects root when possible."""
    abs_path = os.path.abspath(path)
    try:
        rel = os.path.relpath(abs_path, _projects_root())
        if not rel.startswith('..'):
            return rel
    except Exception:
        pass
    return abs_path


def _path_from_storage(value):
    value = str(value or '')
    if not value:
        return value
    if _is_abs(value):
        return os.path.abspath(value)
    return os.path.abspath(os.path.join(_projects_root(), value))


# --------------------------------------------------------------------------
# small helpers

def _safe_name(name):
    name = (name or '').strip()
    for ch in '<>:"/\\|?*':
        name = name.replace(ch, '_')
    name = name.strip(' .')
    return name


def _is_design(doc):
    try:
        return adsk.fusion.Design.cast(
            doc.products.itemByProductType('DesignProductType')) is not None
    except Exception:
        return False


def _design_of(doc):
    try:
        return adsk.fusion.Design.cast(
            doc.products.itemByProductType('DesignProductType'))
    except Exception:
        return None


def _doc_path(doc):
    try:
        attr = doc.attributes.itemByName(ATTR_GROUP, ATTR_PATH)
        return _path_from_storage(attr.value) if attr else None
    except Exception:
        return None


def _set_doc_path(doc, path):
    try:
        value = _path_for_storage(path)
        attr = doc.attributes.itemByName(ATTR_GROUP, ATTR_PATH)
        if attr:
            attr.value = value
        else:
            doc.attributes.add(ATTR_GROUP, ATTR_PATH, value)
    except Exception:
        _log('set attribute failed:\n' + traceback.format_exc())


def _doc_info(doc):
    info = {
        'name': doc.name,
        'path': _doc_path(doc),
        'is_modified': bool(doc.isModified),
        'is_active': bool(doc.isActive),
        'bodies': 0,
    }
    design = _design_of(doc)
    if design is not None:
        try:
            info['bodies'] = design.rootComponent.bRepBodies.count
        except Exception:
            pass
    return info


# --------------------------------------------------------------------------
# exports

def _export_f3d(doc, path):
    design = _design_of(doc)
    if design is None:
        raise RuntimeError(_t('not_design'))
    path = os.path.abspath(path)
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    design.exportManager.execute(
        design.exportManager.createFusionArchiveExportOptions(path))
    return path


def _export_stl(doc, path):
    design = _design_of(doc)
    if design is None:
        raise RuntimeError(_t('not_design'))
    comp = design.rootComponent
    if comp.bRepBodies.count == 0:
        raise RuntimeError(_t('no_bodies'))
    geom = comp.bRepBodies.item(0) if comp.bRepBodies.count == 1 else comp
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    em = design.exportManager
    opts = em.createSTLExportOptions(geom, path)
    try:
        opts.isBinaryFormat = True
    except Exception:
        pass
    try:
        opts.meshRefinement = \
            adsk.fusion.MeshRefinementSettings.MeshRefinementHigh
    except Exception:
        pass
    em.execute(opts)
    return path


def _export_step(doc, path):
    design = _design_of(doc)
    if design is None:
        raise RuntimeError(_t('not_design'))
    if design.rootComponent.bRepBodies.count == 0:
        raise RuntimeError(_t('no_bodies'))
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    em = design.exportManager
    # geometry is optional here; STEPExportOptions takes a Component. Omitting
    # it exports the root component with all its contents.
    em.execute(em.createSTEPExportOptions(path))
    return path


def _export_labels(res):
    """Names of the extra formats that were written / have failed."""
    done = [lbl for key, lbl in (('stl', 'STL'), ('step', 'STEP'))
            if res.get(key)]
    failed = [lbl + ': ' + str(res[key + '_error'])
              for key, lbl in (('stl', 'STL'), ('step', 'STEP'))
              if res.get(key + '_error')]
    return done, failed


def _save_message(res):
    done, failed = _export_labels(res)
    if failed:
        return _t('saved_err', path=res['path'], err='; '.join(failed))
    if done:
        return _t('saved_extra', path=res['path'], extra=', '.join(done))
    return _t('saved', path=res['path'])


def _save_doc(doc, path=None, also_stl=None, also_step=None):
    if also_stl is None:
        also_stl = bool(_state['settings'].get('auto_stl_on_save'))
    if also_step is None:
        also_step = bool(_state['settings'].get('auto_step_on_save'))
    path = path or _doc_path(doc)
    if not path:
        path = os.path.join(_projects_root(),
                            _safe_name(doc.name) + '.f3d')
    _export_f3d(doc, path)
    _set_doc_path(doc, path)
    try:
        doc.name = os.path.splitext(os.path.basename(path))[0]
    except Exception:
        pass
    base = os.path.splitext(path)[0]
    res = {'path': path, 'stl': None, 'stl_error': None,
           'step': None, 'step_error': None}
    if also_stl:
        try:
            res['stl'] = _export_stl(doc, base + '.stl')
        except Exception as exc:
            res['stl_error'] = str(exc)
    if also_step:
        try:
            res['step'] = _export_step(doc, base + '.stp')
        except Exception as exc:
            res['step_error'] = str(exc)
    return res


def _drive_native_save(target):
    """Drive Fusion's Save Local dialog to an exact path.

    Fusion does not expose the path chosen in that native dialog, so we
    prefill it ourselves and confirm the overwrite prompt. Runs on a worker
    thread while the main thread is inside the modal dialog.
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        WM_SETTEXT = 0x000C
        BM_CLICK = 0x00F5
        pid = os.getpid()

        def enum_windows():
            out = []

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def callback(hwnd, lparam):
                proc = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc))
                if proc.value == pid and user32.IsWindowVisible(hwnd):
                    out.append(hwnd)
                return True

            user32.EnumWindows(callback, 0)
            return out

        def class_name(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, buf, 256)
            return buf.value

        def child_by_id(hwnd, control_id, cls):
            found = []

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def callback(child, lparam):
                if user32.GetDlgCtrlID(child) == control_id \
                        and class_name(child) == cls:
                    found.append(child)
                return True

            user32.EnumChildWindows(hwnd, callback, 0)
            return found[0] if found else None

        def find_save_dialog():
            for hwnd in enum_windows():
                if class_name(hwnd) != '#32770':
                    continue
                edit = child_by_id(hwnd, 1001, 'Edit')
                save = child_by_id(hwnd, 1, 'Button')
                if edit and save:
                    return hwnd, edit, save
            return None, None, None

        def cancel_dialog(hwnd):
            try:
                user32.PostMessageW(hwnd, 0x0010, 0, 0)
            except Exception:
                pass

        def find_and_cancel(timeout=10):
            end = time.time() + timeout
            while time.time() < end:
                hwnd, edit, save = find_save_dialog()
                if hwnd:
                    cancel_dialog(hwnd)
                    return True
                time.sleep(0.2)
            return False

        # Move the existing target aside so Save Local does not ask about
        # replacing it (that confirmation cannot be automated reliably).
        backup = None
        if os.path.isfile(target):
            backup = target + '.native_bak'
            try:
                if os.path.exists(backup):
                    os.remove(backup)
                os.replace(target, backup)
            except Exception:
                backup = None
                _log('native save: cannot move existing file aside')
        if backup is None and os.path.exists(target):
            find_and_cancel()
            _log('native save aborted: target file is locked')
            return

        hwnd = edit = save = None
        end = time.time() + 20
        while time.time() < end and not hwnd:
            hwnd, edit, save = find_save_dialog()
            if not hwnd:
                time.sleep(0.2)
        if not hwnd:
            _log('native save: dialog not found')
            if backup:
                try:
                    os.replace(backup, target)
                except Exception:
                    pass
            return

        user32.SendMessageW(edit, WM_SETTEXT, 0, ctypes.c_wchar_p(target))
        time.sleep(0.2)
        user32.SendMessageW(save, BM_CLICK, 0, 0)

        end = time.time() + 30
        while time.time() < end and user32.IsWindow(hwnd):
            time.sleep(0.2)
        for _ in range(50):
            if os.path.isfile(target):
                break
            time.sleep(0.2)
        if os.path.isfile(target):
            if backup:
                try:
                    os.remove(backup)
                except Exception:
                    pass
            # Give documentSaved a moment to update the doc attribute.
            end = time.time() + 5
            while time.time() < end and _state.get('native_target'):
                time.sleep(0.1)
        else:
            _log('native save cancelled')
            if backup:
                try:
                    os.replace(backup, target)
                except Exception:
                    pass
    except Exception:
        _log('native save driver failed:\n' + traceback.format_exc())
    finally:
        _state['native_target'] = None
        _state['native_save_pending'] = False


def _next_version_path(path):
    """<name>.f3d -> <name>_v2.f3d -> <name>_v3.f3d ... (first free)."""
    base, ext = os.path.splitext(os.path.abspath(path))
    match = re.match(r'^(.*)_v(\d+)$', base)
    if match:
        stem, number = match.group(1), int(match.group(2)) + 1
    else:
        stem, number = base, 2
    while True:
        candidate = '%s_v%d%s' % (stem, number, ext)
        if not os.path.exists(candidate):
            return candidate
        number += 1


def _make_backup(folder):
    """Zip a project folder into <projects_root>/_backups/."""
    settings = _state['settings']
    backups_dir = os.path.join(_projects_root(), '_backups')
    os.makedirs(backups_dir, exist_ok=True)
    base = os.path.basename(os.path.abspath(folder).rstrip('\\/')) or 'project'
    stamp = time.strftime('%Y%m%d-%H%M%S')
    zip_path = os.path.join(backups_dir, '%s_%s.zip' % (base, stamp))
    suffix = 1
    while os.path.exists(zip_path):
        zip_path = os.path.join(
            backups_dir, '%s_%s_%d.zip' % (base, stamp, suffix))
        suffix += 1
    count = 0
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames[:] = [
                d for d in dirnames
                if d not in ('_backups', '__pycache__') and not d.startswith('.')
            ]
            for filename in filenames:
                full = os.path.join(dirpath, filename)
                if os.path.abspath(full) == os.path.abspath(zip_path):
                    continue
                try:
                    archive.write(full, os.path.relpath(full, folder))
                    count += 1
                except Exception:
                    _log('backup skip %s:\n%s' % (full, traceback.format_exc()))
    return zip_path, count


# --------------------------------------------------------------------------
# folder scan

_FILE_KINDS = {
    '.f3d': 'f3d',
    '.stl': 'stl',
    '.step': 'step',
    '.stp': 'step',
}


def _scan_tree(root):
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        return None
    max_depth = int(_state['settings'].get('max_scan_depth') or 6)

    def walk(path, depth):
        node = {'name': os.path.basename(path) or path, 'path': path,
                'dirs': [], 'files': []}
        try:
            entries = sorted(os.scandir(path),
                             key=lambda e: (not e.is_dir(), e.name.lower()))
        except Exception:
            return node
        for e in entries:
            if e.name.startswith('.') or e.name in ('__pycache__', '_backups'):
                continue
            try:
                is_dir = e.is_dir()
            except Exception:
                continue
            if is_dir:
                if depth < max_depth:
                    child = walk(e.path, depth + 1)
                    if _state['settings'].get('show_empty_folders', False) or child['dirs'] or child['files']:
                        node['dirs'].append(child)
            else:
                base, ext = os.path.splitext(e.name)
                kind = _FILE_KINDS.get(ext.lower())
                if not kind:
                    continue
                try:
                    st = e.stat()
                    size = st.st_size
                    mtime = time.strftime('%d.%m.%Y %H:%M',
                                          time.localtime(st.st_mtime))
                except Exception:
                    size, mtime = 0, ''
                node['files'].append({
                    'name': e.name,
                    'base': base,
                    'ext': ext.lstrip('.').lower(),
                    'kind': kind,
                    'path': e.path,
                    'size': size,
                    'mtime': mtime,
                })
        return node

    return walk(root, 0)


def _folder_list(root, max_depth=3):
    """Flat list of folders below root, used for the 'save as' target."""
    result = []
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        return result

    def walk(path, depth, rel):
        result.append({'path': path, 'rel': rel or '.'})
        if depth >= max_depth:
            return
        try:
            for e in sorted(os.scandir(path), key=lambda x: x.name.lower()):
                if e.is_dir() and not e.name.startswith('.') \
                        and e.name != '__pycache__':
                    walk(e.path, depth + 1,
                         (rel + '/' + e.name) if rel else e.name)
        except Exception:
            pass

    walk(root, 0, '')
    return result


# --------------------------------------------------------------------------
# document operations

def _open_path(path):
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise RuntimeError(_t('file_not_found', path=path))
    app = _state['app']
    for i in range(app.documents.count):
        d = app.documents.item(i)
        p = _doc_path(d)
        if p and os.path.normcase(os.path.abspath(p)) == os.path.normcase(path):
            d.activate()
            return d
    opts = app.importManager.createFusionArchiveImportOptions(path)
    doc = app.importManager.importToNewDocument(opts)
    base = os.path.splitext(os.path.basename(path))[0]
    try:
        doc.name = base
    except Exception:
        pass
    _set_doc_path(doc, path)
    doc.activate()
    return doc


def _new_design(folder, name):
    app = _state['app']
    folder = os.path.abspath(folder or _projects_root())
    name = _safe_name(name) or 'Design'
    path = os.path.join(folder, name + '.f3d')
    if os.path.exists(path):
        raise RuntimeError(_t('file_exists', path=path))
    os.makedirs(folder, exist_ok=True)
    doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    try:
        doc.name = name
    except Exception:
        pass
    _set_doc_path(doc, path)
    _export_f3d(doc, path)
    return doc


# --------------------------------------------------------------------------
# palette payload / actions

def _payload(message=None):
    app = _state['app']
    root = _projects_root()
    if _state.get('native_save_pending') and \
            time.time() - _state.get('native_save_ts', 0.0) > 900:
        _state['native_save_pending'] = False
    current = app.activeDocument if app else None
    docs = []
    if app:
        for i in range(app.documents.count):
            docs.append(_doc_info(app.documents.item(i)))
    payload = {
        'settings': _state['settings'],
        'root': root,
        'root_raw': _state['settings'].get('projects_root'),
        'portable_root': _portable_root() or '',
        'lang': _lang(),
        'root_exists': os.path.isdir(root),
        'tree': _scan_tree(root),
        'folders': _folder_list(root),
        'current': _doc_info(current) if current else None,
        'documents': docs,
        'version': getattr(app, 'version', ''),
        'message': message or '',
    }
    return payload


def _push_state(message=None):
    palette = _state.get('palette')
    if palette is None:
        return
    try:
        if not palette.isVisible:
            return
        _state['last_status'] = message or ''
        palette.sendInfoToHTML(
            'state', json.dumps(_payload(message), ensure_ascii=False))
    except Exception:
        # The palette HTML may not be loaded yet or Fusion may not have a
        # document area (Home screen); the page asks for state itself.
        pass


def _action(name, data):
    app = _state['app']
    settings = _state['settings']

    if name == 'state':
        return _payload()

    if name == 'set_root':
        raw = (data.get('path') or '').strip()
        if not raw:
            raise RuntimeError(_t('empty_path'))
        path = _resolve_path(raw)
        if not os.path.isdir(path):
            os.makedirs(path, exist_ok=True)
        settings['projects_root'] = _store_root(raw)
        _save_settings()
        return _payload(_t('root_set', path=path))

    if name == 'set_setting':
        key = data.get('key')
        if key == 'ui_language':
            value = str(data.get('value') or 'en').lower()
            settings['ui_language'] = value if value in I18N else 'en'
            _save_settings()
        elif key in ('auto_stl_on_save', 'auto_step_on_save', 'take_over_save',
                     'open_palette_on_startup', 'start_with_local_design',
                     'show_empty_folders', 'expand_first_level'):
            settings[key] = bool(data.get('value'))
            _save_settings()
        return _payload()

    if name == 'open':
        path = _resolve_path(data.get('path') or '', _projects_root())
        doc = _open_path(path)
        return _payload(_t('opened', name=doc.name))

    if name == 'new':
        folder = data.get('folder')
        if folder:
            folder = _resolve_path(folder, _projects_root())
        doc = _new_design(folder, data.get('name'))
        return _payload(_t('project_created', path=_doc_path(doc)))

    if name == 'new_folder':
        parent = data.get('parent') or _projects_root()
        parent = _resolve_path(parent, _projects_root())
        name = _safe_name(data.get('name'))
        if not name:
            raise RuntimeError(_t('folder_name_required'))
        path = os.path.join(parent, name)
        if os.path.exists(path):
            raise RuntimeError(_t('already_exists', path=path))
        os.makedirs(path)
        return _payload(_t('folder_created', path=path))

    if name in ('save', 'save_as'):
        doc = app.activeDocument
        if doc is None:
            raise RuntimeError(_t('no_active_doc'))
        if name == 'save':
            res = _save_doc(doc, _doc_path(doc))
        else:
            folder = data.get('folder') or _projects_root()
            folder = _resolve_path(folder, _projects_root())
            fname = _safe_name(data.get('name')) or _safe_name(doc.name)
            if not fname:
                raise RuntimeError(_t('choose_file_name'))
            path = os.path.join(folder, fname + '.f3d')
            res = _save_doc(doc, path)
        return _payload(_save_message(res))

    if name == 'save_native':
        # Native Fusion save that binds the document to its project .f3d.
        # The path is known, so the dialog is prefilled and confirmed by a
        # worker thread; Ctrl+S works natively afterwards.
        doc = app.activeDocument
        if doc is None:
            raise RuntimeError(_t('no_active_doc'))
        path = _doc_path(doc)
        if not path:
            raise RuntimeError(_t('save_as_first'))
        path = os.path.abspath(path)
        cmd = _state['app'].userInterface.commandDefinitions.itemById(
            'SaveDocumentCommand')
        if cmd is None:
            raise RuntimeError(_t('save_local_command_missing'))
        _state['native_target'] = path
        _state['native_save_pending'] = True
        _state['native_save_ts'] = time.time()
        threading.Thread(target=_drive_native_save, args=(path,),
                         daemon=True).start()
        try:
            cmd.execute()
        except Exception:
            _state['native_target'] = None
            _state['native_save_pending'] = False
            raise
        return _payload(_t('linking', path=path))

    if name == 'fork':
        doc = app.activeDocument
        if doc is None:
            raise RuntimeError(_t('no_active_doc'))
        src = _doc_path(doc)
        if not src or not os.path.isfile(src):
            raise RuntimeError(_t('save_first'))
        new_path = _next_version_path(src)
        res = _save_doc(doc, new_path)
        try:
            doc.name = os.path.splitext(os.path.basename(new_path))[0]
        except Exception:
            pass
        _set_doc_path(doc, new_path)
        msg = _t('fork_done', name=os.path.basename(new_path))
        done, failed = _export_labels(res)
        if done:
            msg += ' (+%s)' % ', '.join(done)
        if failed:
            msg += ' [%s]' % '; '.join(failed)
        return _payload(msg)

    if name == 'backup':
        doc = app.activeDocument
        src = _doc_path(doc) if doc else None
        folder = os.path.dirname(src) if src else None
        if not folder:
            folder = data.get('folder')
        if folder:
            folder = _resolve_path(folder, _projects_root())
        if not folder or not os.path.isdir(folder):
            raise RuntimeError(_t('choose_folder'))
        root = _projects_root()
        if os.path.normcase(os.path.abspath(folder)) == os.path.normcase(root):
            raise RuntimeError(_t('not_root'))
        zip_path, count = _make_backup(folder)
        return _payload(_t('backup_done',
                           name=os.path.basename(zip_path), count=count))

    if name == 'export_stl':
        doc = app.activeDocument
        if doc is None:
            raise RuntimeError(_t('no_active_doc'))
        path = data.get('path')
        if not path:
            base = _doc_path(doc) or os.path.join(
                _projects_root(), _safe_name(doc.name) + '.f3d')
            path = os.path.splitext(base)[0] + '.stl'
        out = _export_stl(doc, path)
        return _payload('STL: %s' % out)

    if name == 'reveal':
        path = data.get('path')
        if path:
            path = _resolve_path(path, _projects_root())
        if path and os.path.isfile(path):
            subprocess.Popen('explorer /select,"%s"' % os.path.normpath(path))
        elif path and os.path.isdir(path):
            os.startfile(path)
        return _payload()

    if name == 'response':
        # Internal palette plumbing may send this action; ignore it.
        return _payload()

    raise RuntimeError(_t('unknown_action', name=name))


# --------------------------------------------------------------------------
# event handlers

class _HtmlHandler(adsk.core.HTMLEventHandler):
    def notify(self, args):
        try:
            if args.action == 'state':
                _state['state_calls'] = _state.get('state_calls', 0) + 1
                if _state['state_calls'] <= 3:
                    _log('state request #%d' % _state['state_calls'])
            else:
                _log('html action: %s' % args.action)
        except Exception:
            pass
        try:
            data = json.loads(args.data) if args.data else {}
        except Exception:
            data = {}
        try:
            result = _action(args.action, data)
            args.returnData = json.dumps(
                {'ok': True, 'state': result}, ensure_ascii=False)
        except Exception:
            _log('action %r failed:\n%s' % (args.action, traceback.format_exc()))
            args.returnData = json.dumps(
                {'ok': False, 'error': traceback.format_exc()},
                ensure_ascii=False)


class _SavingHandler(adsk.core.DocumentEventHandler):
    def notify(self, args):
        try:
            doc = args.document
            if doc is None or not _is_design(doc):
                return
            full = args.fullPath or ''
            _log('documentSaving: fullPath=%r pending=%r'
                 % (full, _state.get('native_save_pending')))

            # Fusion's own "Save Local" command is running; let it save.
            if _state.get('native_save_pending') and \
                    time.time() - _state.get('native_save_ts', 0.0) < 900:
                _state['native_save_pending'] = False
                _log('native local save allowed')
                return

            # A save that already carries an absolute filesystem path.
            if full and os.path.isabs(full):
                _set_doc_path(doc, full)
                _log('absolute path save allowed -> %s' % full)
                return

            # Otherwise Fusion is trying a cloud/hub save, which cannot work
            # offline. Cancel it and export the document to its local path.
            if not _state['settings'].get('take_over_save'):
                return
            path = _doc_path(doc)
            if not path:
                path = os.path.join(_projects_root(),
                                    _safe_name(doc.name) + '.f3d')
            args.isOperationCancelled = True
            args.cancelReason = 'Local Projects: %s' % path
            res = _save_doc(doc, path)
            _log('saving intercepted -> %s' % res['path'])
            _push_state(_save_message(res))
        except Exception:
            _log('saving handler failed:\n' + traceback.format_exc())


class _SavedHandler(adsk.core.DocumentEventHandler):
    def notify(self, args):
        try:
            doc = args.document
            target = _state.get('native_target')
            if doc is None or not target or not _is_design(doc):
                return
            path = os.path.abspath(target)
            current = _doc_path(doc)
            if not current or os.path.normcase(os.path.abspath(current)) != \
                    os.path.normcase(path):
                _set_doc_path(doc, path)
            base = os.path.splitext(os.path.basename(path))[0]
            if doc.name != base:
                try:
                    doc.name = base
                except Exception:
                    pass
            _log('native bound -> %s' % path)
            _push_state(_t('linked', path=path))
            _state['native_target'] = None
        except Exception:
            _log('saved handler failed:\n' + traceback.format_exc())


class _ClosingHandler(adsk.core.DocumentEventHandler):
    def notify(self, args):
        try:
            doc = args.document
            if doc is None or not _is_design(doc):
                return
            path = _doc_path(doc)
            if path:
                _save_doc(doc, path)
                _log('backup on close -> %s' % path)
        except Exception:
            _log('closing handler failed:\n' + traceback.format_exc())


class _RefreshHandler(adsk.core.DocumentEventHandler):
    def notify(self, args):
        try:
            if _state['settings'].get('open_palette_on_startup') \
                    and _state.get('palette') is None:
                _show_palette()
            else:
                _push_state()
            if not _state.get('panel_ready') and _state.get('app') \
                    and _state['app'].activeDocument is not None:
                _add_button()
        except Exception:
            _log('refresh handler failed:\n' + traceback.format_exc())


class _NativeSaveCreated(adsk.core.CommandCreatedEventHandler):
    """Marks that Fusion's own Save Local command is running."""

    def notify(self, args):
        _state['native_save_pending'] = True
        _log('native save command created')
        try:
            done = _NativeSaveDestroyed()
            args.command.destroy.add(done)
            _state['handlers'].append(done)
        except Exception:
            _log('native save destroy hook failed:\n'
                 + traceback.format_exc())


class _NativeSaveDestroyed(adsk.core.CommandEventHandler):
    def notify(self, args):
        _state['native_save_pending'] = False
        _log('native save command finished')


def _hook_native_save():
    try:
        cmd = _state['app'].userInterface.commandDefinitions.itemById(
            'SaveDocumentCommand')
        if cmd is not None:
            cmd.commandCreated.add(_NativeSaveCreated())
            _log('Save Local command hooked')
    except Exception:
        _log('hook native save failed:\n' + traceback.format_exc())


class _CommandCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            _log('command clicked')
            app = _state['app']
            if app.activeDocument is None and \
                    _state['settings'].get('start_with_local_design', True):
                try:
                    app.documents.add(
                        adsk.core.DocumentTypes.FusionDesignDocumentType)
                except Exception:
                    _log('command design failed:\n'
                         + traceback.format_exc())
            _show_palette()
        except Exception:
            _log('command failed:\n' + traceback.format_exc())


class _PaletteClosedHandler(adsk.core.UserInterfaceGeneralEventHandler):
    def notify(self, args):
        _state['palette'] = None


def _add_handler(event, handler):
    event.add(handler)
    _state['handlers'].append(handler)


# --------------------------------------------------------------------------
# UI

def _show_palette():
    app = _state['app']
    if app is None or app.activeDocument is None:
        # Palettes need a document area; on the Home screen Fusion raises
        # "InternalValidationError : pArea". We simply wait for a document.
        _log('palette deferred: no active document')
        return None
    ui = app.userInterface
    palette = ui.palettes.itemById(PALETTE_ID)
    if palette is None:
        url = os.path.join(ADDIN_DIR, 'palette.html').replace('\\', '/')
        palette = ui.palettes.add(PALETTE_ID, CMD_NAME, url, True, True, True,
                                  520, 780, True)
        html_handler = _HtmlHandler()
        palette.incomingFromHTML.add(html_handler)
        _state['html_handler'] = html_handler  # keep a strong reference
        closed_handler = _PaletteClosedHandler()
        palette.closed.add(closed_handler)
        _state['palette_closed_handler'] = closed_handler
        try:
            palette.dockingState = \
                adsk.core.PaletteDockingStates.PaletteDockStateRight
        except Exception:
            pass
    _state['palette'] = palette
    try:
        palette.isVisible = True
    except Exception:
        _log('palette show failed:\n' + traceback.format_exc())
        return None
    _push_state()
    return palette


def _solid_tab(ui):
    """The SOLID toolbar tab of the Design workspace (tabbed UI)."""
    try:
        for i in range(ui.allToolbarTabs.count):
            t = ui.allToolbarTabs.item(i)
            if t.id == 'SolidTab':
                return t
    except Exception:
        pass
    try:
        return ui.activeToolbarTab
    except Exception:
        return None


def _utilities_tab(ui):
    """The Design workspace UTILITIES tab (contains SolidScriptsAddinsPanel)."""
    try:
        for i in range(ui.allToolbarTabs.count):
            try:
                tab = ui.allToolbarTabs.item(i)
                if tab.id != 'ToolsTab':
                    continue
                ids = [tab.toolbarPanels.item(j).id
                       for j in range(tab.toolbarPanels.count)]
                if 'SolidScriptsAddinsPanel' in ids:
                    return tab
            except Exception:
                pass
    except Exception:
        pass
    return None


def _all_panels(ui):
    holders = []
    try:
        for i in range(ui.allToolbarPanels.count):
            holders.append(ui.allToolbarPanels.item(i))
    except Exception:
        pass
    try:
        for i in range(ui.workspaces.count):
            try:
                ws = ui.workspaces.item(i)
                for j in range(ws.toolbarPanels.count):
                    holders.append(ws.toolbarPanels.item(j))
            except Exception:
                pass
    except Exception:
        pass
    try:
        for i in range(ui.allToolbarTabs.count):
            try:
                tab = ui.allToolbarTabs.item(i)
                for j in range(tab.toolbarPanels.count):
                    holders.append(tab.toolbarPanels.item(j))
            except Exception:
                pass
    except Exception:
        pass
    return holders


def _remove_command_controls(ui):
    """Delete every control that points at our command (all tabs/panels)."""
    removed = 0
    for panel in _all_panels(ui):
        try:
            control = panel.controls.itemById(CMD_ID)
            if control is not None:
                control.deleteMe()
                removed += 1
        except Exception:
            pass
    return removed


def _add_button():
    ui = _state['app'].userInterface
    _state['panel_ready'] = False

    # Recreate the definition each time so its commandCreated handler is
    # always alive (a handler without a Python reference is garbage collected
    # and the button silently stops working).
    _remove_command_controls(ui)
    old = ui.commandDefinitions.itemById(CMD_ID)
    if old is not None:
        try:
            old.deleteMe()
        except Exception:
            pass

    cmd_def = ui.commandDefinitions.addButtonDefinition(
        CMD_ID, CMD_NAME, 'Локальное управление проектами (без облака)',
        ICON_FOLDER)
    cmd_handler = _CommandCreatedHandler()
    cmd_def.commandCreated.add(cmd_handler)
    _state['cmd_handler'] = cmd_handler
    _state['cmd_def'] = cmd_def

    # A dedicated "LOCAL" panel in the SOLID toolbar, right after CREATE.
    # In the tabbed UI panels must be added to the toolbar tab, not to the
    # workspace (workspace panels do not render).
    tab = _solid_tab(ui)
    if tab is None:
        return
    # Remove a panel from the previous version (Fusion remembers panel slots
    # by id, so a fresh id is used to place LOCAL at the very end).
    legacy = tab.toolbarPanels.itemById(PANEL_ID_LOCAL_LEGACY)
    if legacy is not None:
        try:
            legacy.deleteMe()
        except Exception:
            _log('legacy panel delete failed:\n' + traceback.format_exc())
    panel = tab.toolbarPanels.itemById(PANEL_ID_LOCAL)
    if panel is None:
        try:
            panel = tab.toolbarPanels.add(PANEL_ID_LOCAL, 'Local', '', False)
        except Exception:
            _log('panel create failed:\n' + traceback.format_exc())
            panel = None
    if panel is not None:
        panel.controls.addCommand(cmd_def, '', False)
        _state['panel_ready'] = True

    # Duplicate in UTILITIES (ADD-INS tab) at the end of the ribbon.
    util_tab = _utilities_tab(ui)
    if util_tab is not None:
        util_panel = util_tab.toolbarPanels.itemById(PANEL_ID_UTIL)
        if util_panel is None:
            try:
                util_panel = util_tab.toolbarPanels.add(
                    PANEL_ID_UTIL, 'Local', '', False)
            except Exception:
                _log('util panel create failed:\n' + traceback.format_exc())
                util_panel = None
        if util_panel is not None \
                and util_panel.controls.itemById(CMD_ID) is None:
            util_panel.controls.addCommand(cmd_def, '', False)

    # Remove the old copy in UTILITIES/ADD-INS to avoid duplicates.
    ws = ui.workspaces.itemById(WORKSPACE_ID)
    if ws is not None:
        legacy = ws.toolbarPanels.itemById(PANEL_ID)
        if legacy is not None:
            control = legacy.controls.itemById(CMD_ID)
            if control is not None:
                try:
                    control.deleteMe()
                except Exception:
                    pass


# --------------------------------------------------------------------------
# Ctrl+S hotkey

class _SaveHotkeyHandler(adsk.core.CustomEventHandler):
    """Runs on Fusion's main thread when Ctrl+S is pressed over Fusion."""

    def notify(self, args):
        try:
            app = _state['app']
            doc = app.activeDocument
            if doc is None or not _is_design(doc):
                return
            res = _save_doc(doc, _doc_path(doc))
            _log('hotkey save -> %s' % res['path'])
            _push_state(_save_message(res))
        except Exception:
            _log('hotkey save failed:\n' + traceback.format_exc())


def _hotkey_loop():
    """Swallows Ctrl+S while a Fusion window is focused and saves locally.

    Fusion's own Save command is cloud-only and does nothing for documents
    created through the API, so Ctrl+S has to be intercepted. A low-level
    keyboard hook is used instead of RegisterHotKey: it does not depend on
    which window was focused when the key is pressed, so it also works right
    after switching to Fusion and while the palette has focus. Everywhere else
    the hook passes the key through untouched.
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL('user32', use_last_error=True)
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

        WH_KEYBOARD_LL = 13
        WM_KEYDOWN = 0x0100
        WM_SYSKEYDOWN = 0x0104
        VK_CONTROL = 0x11
        VK_S = 0x53
        PM_REMOVE = 0x0001

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [('vkCode', wintypes.DWORD),
                        ('scanCode', wintypes.DWORD),
                        ('flags', wintypes.DWORD),
                        ('time', wintypes.DWORD),
                        ('dwExtraInfo', ctypes.c_size_t)]

        LRESULT = ctypes.c_ssize_t
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int,
                                      ctypes.c_size_t, ctypes.c_ssize_t)

        user32.CallNextHookEx.restype = LRESULT
        user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                          ctypes.c_size_t, ctypes.c_ssize_t]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC,
                                             ctypes.c_void_p, wintypes.DWORD]
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG),
                                        wintypes.HWND, wintypes.UINT,
                                        wintypes.UINT, wintypes.UINT]
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]

        pid = os.getpid()

        def in_fusion(hwnd):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            return owner.value == pid

        def proc(ncode, wparam, lparam):
            try:
                if ncode == 0 and wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    info = ctypes.cast(
                        lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if info.vkCode == VK_S:
                        ctrl = bool(user32.GetAsyncKeyState(VK_CONTROL)
                                    & 0x8000)
                        fg = user32.GetForegroundWindow()
                        if ctrl and not _state.get('native_save_pending') \
                                and in_fusion(fg):
                            _state['app'].fireCustomEvent(HOTKEY_EVENT, '')
                            return 1
            except Exception:
                _log('ctrl+s hook callback failed:\n'
                     + traceback.format_exc())
            return user32.CallNextHookEx(None, ncode, wparam, lparam)

        callback = HOOKPROC(proc)
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, callback, None, 0)
        _state['hotkey_hook'] = (hook, callback)
        if not hook:
            _log('ctrl+s hook install failed, err=%s'
                 % kernel32.GetLastError())
            return
        _log('ctrl+s hook installed')

        msg = wintypes.MSG()
        while not _state.get('hotkey_stop'):
            if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            else:
                time.sleep(0.03)
        try:
            user32.UnhookWindowsHookEx(hook)
        except Exception:
            pass
        _state['hotkey_hook'] = None
        _log('ctrl+s hook removed')
    except Exception:
        _log('ctrl+s hook loop failed:\n' + traceback.format_exc())


def _start_hotkey():
    try:
        _state['hotkey_stop'] = False
        event = _state['app'].registerCustomEvent(HOTKEY_EVENT)
        if event is not None:
            handler = _SaveHotkeyHandler()
            event.add(handler)
            _state['hotkey_handler'] = handler
            _state['hotkey_event'] = event
            _log('ctrl+s custom event registered')
        else:
            _log('ctrl+s custom event NOT registered')
        thread = threading.Thread(target=_hotkey_loop, daemon=True)
        thread.start()
        _state['hotkey_thread'] = thread
        _log('ctrl+s hook thread started')
    except Exception:
        _log('ctrl+s hotkey start failed:\n' + traceback.format_exc())


def _stop_hotkey():
    try:
        _state['hotkey_stop'] = True
        if _state.get('app'):
            _state['app'].unregisterCustomEvent(HOTKEY_EVENT)
    except Exception:
        _log('ctrl+s hotkey stop failed:\n' + traceback.format_exc())


def run(context):
    try:
        _state['app'] = adsk.core.Application.get()
        _state['settings'] = _load_settings()
        app = _state['app']

        _add_handler(app.documentSaving, _SavingHandler())
        _add_handler(app.documentSaved, _SavedHandler())
        _add_handler(app.documentClosing, _ClosingHandler())
        _add_handler(app.documentActivated, _RefreshHandler())
        _add_handler(app.documentClosed, _RefreshHandler())

        _hook_native_save()
        _start_hotkey()

        # The Home screen is cloud-oriented and palettes cannot be shown there.
        # Starting with an empty local design bypasses the hub entirely.
        if app.activeDocument is None and \
                _state['settings'].get('start_with_local_design', True):
            try:
                app.documents.add(
                    adsk.core.DocumentTypes.FusionDesignDocumentType)
                _log('startup design created')
            except Exception:
                _log('startup design failed:\n' + traceback.format_exc())

        # The Design toolbar tab exists once a document is open.
        _add_button()

        if _state['settings'].get('open_palette_on_startup', True):
            _show_palette()
        _log('started, root=%s' % _projects_root())
    except Exception:
        _log('run failed:\n' + traceback.format_exc())


def stop(context):
    try:
        ui = _state['app'].userInterface if _state.get('app') else None
        if ui:
            palette = ui.palettes.itemById(PALETTE_ID)
            if palette:
                palette.deleteMe()
            ws = ui.workspaces.itemById(WORKSPACE_ID)
            if ws is not None:
                legacy = ws.toolbarPanels.itemById(PANEL_ID)
                if legacy is not None:
                    control = legacy.controls.itemById(CMD_ID)
                    if control is not None:
                        try:
                            control.deleteMe()
                        except Exception:
                            pass
            tab = _solid_tab(ui)
            if tab is not None:
                for pid in (PANEL_ID_LOCAL, PANEL_ID_LOCAL_LEGACY):
                    panel = tab.toolbarPanels.itemById(pid)
                    if panel is not None:
                        try:
                            panel.deleteMe()
                        except Exception:
                            pass
            util_tab = _utilities_tab(ui)
            if util_tab is not None:
                panel = util_tab.toolbarPanels.itemById(PANEL_ID_UTIL)
                if panel is not None:
                    try:
                        panel.deleteMe()
                    except Exception:
                        pass
            cmd = ui.commandDefinitions.itemById(CMD_ID)
            if cmd:
                cmd.deleteMe()
        _stop_hotkey()
        _log('stopped')
    except Exception:
        _log('stop failed:\n' + traceback.format_exc())
