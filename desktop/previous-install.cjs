'use strict';

// The desktop side of carrying learner data over from an older DeepSteam
// installed beside this one. scripts/previous_install_migration.py owns the
// move itself (what is copied, the journal, the checks); this module only
// decides when to call it, reads its one-line results and words the startup
// screen. Nothing here reads learner data, paths outside the install, or
// error text, and nothing here throws.

const SCRIPT = ['scripts', 'previous_install_migration.py'];
const WORK_FOLDER = ['data', '.previous-install'];
const JOURNAL = [...WORK_FOLDER, 'journal.json'];
const STARTED_NOTE = 'services-started';
// What a learner means by "my records". Without them "most of it is here" is wrong.
const RECORDS = ['learning-records', 'learning-content'];
const FINAL = new Set(['done', 'partial', 'none', 'skipped']);
const RELAUNCH_FLAG = '--previous-install-relaunched';

const WORDS = Object.freeze({
  zh: {
    moving: '正在把旧版的学习记录搬到新版……',
    movingNote: '旧版的文件只读取、不改动。记录多时需要几分钟，请不要关闭窗口。',
    progress: '已搬 {done}，共 {total}。',
    done: '已把 {version} 的学习记录、工作区和设置搬过来，旧版原样保留。',
    doneAny: '已把旧版的学习记录、工作区和设置搬过来，旧版原样保留。',
    partial: '大部分旧记录已搬过来；有少数没能搬，它们仍完整保存在旧版里。',
    notMoved: '旧版的学习记录没能全部搬过来。它们仍完整保存在旧版里，打开旧版就能看到。',
    reenter: '另外，有 API 密钥这类明文保存的凭据没有一起搬，用到时请在设置里重新填写。',
    reconnect: '这台电脑的当前账户打不开旧版保存的模型连接，请在设置里重新连接模型。',
  },
  en: {
    moving: 'Bringing your learning records over from the earlier version…',
    movingNote: 'The earlier version’s files are only read, never changed. With many records this can take a few minutes; please keep this window open.',
    progress: '{done} of {total} copied.',
    done: 'Your learning records, workspaces and settings from {version} are here. The earlier version is unchanged.',
    doneAny: 'Your learning records, workspaces and settings from the earlier version are here. The earlier version is unchanged.',
    partial: 'Most of your earlier records are here. A few could not be copied; they are still complete in the earlier version.',
    notMoved: 'Your learning records could not all be brought over. They are still complete in the earlier version; open it to see them.',
    reenter: 'Keys saved as plain text (such as API keys) were not copied. Enter them again in Settings when you need them.',
    reconnect: 'This Windows account cannot open the earlier saved model connection. Please connect your model again in Settings.',
  },
  'zh-TW': {
    moving: '正在把舊版的學習記錄搬到新版……',
    movingNote: '舊版的檔案只讀取、不更動。記錄較多時需要幾分鐘，請不要關閉視窗。',
    progress: '已搬 {done}，共 {total}。',
    done: '已把 {version} 的學習記錄、工作區和設定搬過來，舊版原樣保留。',
    doneAny: '已把舊版的學習記錄、工作區和設定搬過來，舊版原樣保留。',
    partial: '大部分舊記錄已搬過來；有少數沒能搬，它們仍完整保存在舊版裡。',
    notMoved: '舊版的學習記錄沒能全部搬過來。它們仍完整保存在舊版裡，打開舊版就能看到。',
    reenter: '另外，API 金鑰這類以明文保存的憑證沒有一起搬，需要時請在設定中重新填寫。',
    reconnect: '這台電腦目前的帳戶打不開舊版儲存的模型連線，請在設定中重新連線模型。',
  },
  ja: {
    moving: '以前の版の学習記録を新しい版に移しています…',
    movingNote: '以前の版のファイルは読み取るだけで、変更しません。記録が多いと数分かかることがあります。ウィンドウは閉じないでください。',
    progress: '{total} のうち {done} を移しました。',
    done: '{version} の学習記録、ワークスペース、設定を移しました。以前の版はそのまま残っています。',
    doneAny: '以前の版の学習記録、ワークスペース、設定を移しました。以前の版はそのまま残っています。',
    partial: '以前の記録のほとんどを移しました。一部は移せませんでしたが、以前の版にすべて残っています。',
    notMoved: '以前の版の学習記録を、すべては移せませんでした。以前の版にはすべて残っているので、そちらを開くと見られます。',
    reenter: '平文で保存されていたキー（API キーなど）は移していません。必要になったら設定で入力し直してください。',
    reconnect: 'この Windows アカウントでは以前のモデル接続を開けません。設定でモデルをもう一度接続してください。',
  },
  ko: {
    moving: '이전 버전의 학습 기록을 새 버전으로 옮기는 중입니다…',
    movingNote: '이전 버전의 파일은 읽기만 하고 바꾸지 않습니다. 기록이 많으면 몇 분 걸릴 수 있으니 창을 닫지 마세요.',
    progress: '{total} 중 {done}을(를) 옮겼습니다.',
    done: '{version}의 학습 기록, 작업 공간, 설정을 옮겼습니다. 이전 버전은 그대로 남아 있습니다.',
    doneAny: '이전 버전의 학습 기록, 작업 공간, 설정을 옮겼습니다. 이전 버전은 그대로 남아 있습니다.',
    partial: '이전 기록 대부분을 옮겼습니다. 일부는 옮기지 못했지만 이전 버전에 모두 남아 있습니다.',
    notMoved: '이전 버전의 학습 기록을 모두 옮기지는 못했습니다. 이전 버전에는 모두 남아 있으니 열어서 볼 수 있습니다.',
    reenter: '일반 텍스트로 저장된 키(API 키 등)는 옮기지 않았습니다. 필요할 때 설정에서 다시 입력해 주세요.',
    reconnect: '이 Windows 계정으로는 이전에 저장된 모델 연결을 열 수 없습니다. 설정에서 모델을 다시 연결해 주세요.',
  },
  de: {
    moving: 'Deine Lerndaten werden aus der früheren Version übernommen…',
    movingNote: 'Die Dateien der früheren Version werden nur gelesen, nie verändert. Bei vielen Einträgen kann das einige Minuten dauern; bitte lass dieses Fenster geöffnet.',
    progress: '{done} von {total} kopiert.',
    done: 'Deine Lerndaten, Arbeitsbereiche und Einstellungen aus {version} sind übernommen. Die frühere Version bleibt unverändert.',
    doneAny: 'Deine Lerndaten, Arbeitsbereiche und Einstellungen aus der früheren Version sind übernommen. Die frühere Version bleibt unverändert.',
    partial: 'Die meisten früheren Einträge sind übernommen. Einige konnten nicht kopiert werden; sie sind in der früheren Version vollständig erhalten.',
    notMoved: 'Deine Lerndaten konnten nicht vollständig übernommen werden. In der früheren Version sind sie vollständig erhalten; öffne sie, um sie zu sehen.',
    reenter: 'Im Klartext gespeicherte Schlüssel (etwa API-Schlüssel) wurden nicht übernommen. Gib sie bei Bedarf in den Einstellungen neu ein.',
    reconnect: 'Dieses Windows-Konto kann die früher gespeicherte Modellverbindung nicht öffnen. Bitte verbinde dein Modell in den Einstellungen neu.',
  },
  fr: {
    moving: 'Transfert de vos données d’apprentissage depuis la version précédente…',
    movingNote: 'Les fichiers de la version précédente sont seulement lus, jamais modifiés. Avec beaucoup de données, cela peut prendre quelques minutes ; gardez cette fenêtre ouverte.',
    progress: '{done} sur {total} copiés.',
    done: 'Vos données d’apprentissage, espaces de travail et réglages de {version} sont là. La version précédente reste inchangée.',
    doneAny: 'Vos données d’apprentissage, espaces de travail et réglages de la version précédente sont là. La version précédente reste inchangée.',
    partial: 'La plupart de vos données précédentes sont là. Quelques-unes n’ont pas pu être copiées ; elles restent complètes dans la version précédente.',
    notMoved: 'Vos données d’apprentissage n’ont pas toutes pu être transférées. Elles restent complètes dans la version précédente ; ouvrez-la pour les voir.',
    reenter: 'Les clés enregistrées en clair (comme les clés d’API) n’ont pas été copiées. Saisissez-les de nouveau dans les réglages si nécessaire.',
    reconnect: 'Ce compte Windows ne peut pas ouvrir la connexion au modèle enregistrée auparavant. Reconnectez votre modèle dans les réglages.',
  },
  es: {
    moving: 'Trayendo tus registros de aprendizaje desde la versión anterior…',
    movingNote: 'Los archivos de la versión anterior solo se leen, nunca se modifican. Con muchos registros puede tardar unos minutos; mantén esta ventana abierta.',
    progress: '{done} de {total} copiados.',
    done: 'Tus registros de aprendizaje, espacios de trabajo y ajustes de {version} ya están aquí. La versión anterior no ha cambiado.',
    doneAny: 'Tus registros de aprendizaje, espacios de trabajo y ajustes de la versión anterior ya están aquí. La versión anterior no ha cambiado.',
    partial: 'La mayoría de tus registros anteriores ya están aquí. Algunos no se pudieron copiar; siguen completos en la versión anterior.',
    notMoved: 'No se pudieron traer todos tus registros de aprendizaje. Siguen completos en la versión anterior; ábrela para verlos.',
    reenter: 'Las claves guardadas como texto sin cifrar (como las claves de API) no se copiaron. Vuelve a escribirlas en Ajustes cuando las necesites.',
    reconnect: 'Esta cuenta de Windows no puede abrir la conexión de modelo guardada antes. Vuelve a conectar tu modelo en Ajustes.',
  },
  pt: {
    moving: 'Trazendo seus registros de aprendizagem da versão anterior…',
    movingNote: 'Os arquivos da versão anterior são apenas lidos, nunca alterados. Com muitos registros, isso pode levar alguns minutos; mantenha esta janela aberta.',
    progress: '{done} de {total} copiados.',
    done: 'Seus registros de aprendizagem, espaços de trabalho e configurações de {version} estão aqui. A versão anterior continua igual.',
    doneAny: 'Seus registros de aprendizagem, espaços de trabalho e configurações da versão anterior estão aqui. A versão anterior continua igual.',
    partial: 'A maior parte dos seus registros anteriores está aqui. Alguns não puderam ser copiados; eles continuam completos na versão anterior.',
    notMoved: 'Nem todos os seus registros de aprendizagem puderam ser trazidos. Eles continuam completos na versão anterior; abra-a para vê-los.',
    reenter: 'Chaves salvas como texto simples (como chaves de API) não foram copiadas. Digite-as de novo nas Configurações quando precisar.',
    reconnect: 'Esta conta do Windows não consegue abrir a conexão de modelo salva anteriormente. Conecte seu modelo de novo nas Configurações.',
  },
  ru: {
    moving: 'Переносим ваши учебные записи из предыдущей версии…',
    movingNote: 'Файлы предыдущей версии только читаются и не изменяются. Если записей много, это может занять несколько минут; не закрывайте это окно.',
    progress: 'Скопировано {done} из {total}.',
    done: 'Учебные записи, рабочие пространства и настройки из {version} перенесены. Предыдущая версия осталась без изменений.',
    doneAny: 'Учебные записи, рабочие пространства и настройки из предыдущей версии перенесены. Предыдущая версия осталась без изменений.',
    partial: 'Большая часть прежних записей перенесена. Некоторые скопировать не удалось; они полностью сохранены в предыдущей версии.',
    notMoved: 'Не все учебные записи удалось перенести. Они полностью сохранены в предыдущей версии; откройте её, чтобы их увидеть.',
    reenter: 'Ключи, сохранённые открытым текстом (например, ключи API), не переносились. При необходимости введите их заново в настройках.',
    reconnect: 'Эта учётная запись Windows не может открыть ранее сохранённое подключение к модели. Подключите модель заново в настройках.',
  },
  vi: {
    moving: 'Đang chuyển hồ sơ học tập từ phiên bản trước sang…',
    movingNote: 'Các tệp của phiên bản trước chỉ được đọc, không bị thay đổi. Nếu có nhiều hồ sơ, việc này có thể mất vài phút; vui lòng giữ cửa sổ này mở.',
    progress: 'Đã sao chép {done} trên {total}.',
    done: 'Hồ sơ học tập, không gian làm việc và cài đặt từ {version} đã được chuyển sang. Phiên bản trước vẫn giữ nguyên.',
    doneAny: 'Hồ sơ học tập, không gian làm việc và cài đặt từ phiên bản trước đã được chuyển sang. Phiên bản trước vẫn giữ nguyên.',
    partial: 'Phần lớn hồ sơ trước đây đã được chuyển sang. Một số không sao chép được; chúng vẫn còn đầy đủ trong phiên bản trước.',
    notMoved: 'Không chuyển được toàn bộ hồ sơ học tập của bạn. Chúng vẫn còn đầy đủ trong phiên bản trước; hãy mở phiên bản đó để xem.',
    reenter: 'Các khóa lưu dưới dạng văn bản thường (như khóa API) không được sao chép. Hãy nhập lại trong Cài đặt khi cần.',
    reconnect: 'Tài khoản Windows này không mở được kết nối mô hình đã lưu trước đây. Vui lòng kết nối lại mô hình trong Cài đặt.',
  },
  ar: {
    moving: 'جارٍ نقل سجلات تعلّمك من الإصدار السابق…',
    movingNote: 'تُقرأ ملفات الإصدار السابق فقط ولا تُغيَّر أبدًا. قد يستغرق ذلك بضع دقائق إذا كانت السجلات كثيرة؛ يُرجى إبقاء هذه النافذة مفتوحة.',
    progress: 'نُسخ {done} من {total}.',
    done: 'نُقلت سجلات التعلّم ومساحات العمل والإعدادات من {version}. بقي الإصدار السابق كما هو.',
    doneAny: 'نُقلت سجلات التعلّم ومساحات العمل والإعدادات من الإصدار السابق. بقي الإصدار السابق كما هو.',
    partial: 'نُقل معظم سجلاتك السابقة. تعذّر نسخ بعضها، لكنها ما زالت كاملة في الإصدار السابق.',
    notMoved: 'تعذّر نقل جميع سجلات تعلّمك. ما زالت كاملة في الإصدار السابق؛ افتحه لرؤيتها.',
    reenter: 'لم تُنسخ المفاتيح المحفوظة كنص عادي (مثل مفاتيح API). أدخلها من جديد في الإعدادات عند الحاجة.',
    reconnect: 'لا يستطيع حساب Windows هذا فتح اتصال النموذج المحفوظ سابقًا. يُرجى توصيل النموذج من جديد في الإعدادات.',
  },
});

function words(language) {
  return WORDS[language] || WORDS.en;
}

function fill(template, values) {
  return template.replace(/\{(\w+)\}/g, (_match, key) => String(values[key] ?? ''));
}

function size(bytes) {
  const value = Number(bytes) || 0;
  if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(1)} GB`;
  if (value >= 1024 ** 2) return `${Math.max(1, Math.round(value / 1024 ** 2))} MB`;
  return `${Math.max(1, Math.round(value / 1024))} KB`;
}

function journalState({ fs, path, stateRoot }) {
  if (!stateRoot) return 'unavailable';
  try {
    const value = JSON.parse(fs.readFileSync(path.join(stateRoot, ...JOURNAL), 'utf8').replace(/^\uFEFF/, ''));
    return typeof value?.state === 'string' ? value.state : null;
  } catch (error) {
    return error?.code === 'ENOENT' ? null : 'unreadable';
  }
}

// Before the window opens: absent journal (first launch), a deferred move,
// or a move that stopped before the window profile was copied.
function profilePhaseNeeded(state) {
  return state === null || state === 'pending' || state === 'copying';
}

function dataPhaseNeeded(state) {
  return state === 'pending' || state === 'copying' || state === 'profile_done';
}

function childEnvironment(env) {
  const clean = { ...env };
  for (const key of Object.keys(clean)) if (key.endsWith('_API_KEY') || ['ANTHROPIC_AUTH_TOKEN', 'OPENAI_BASE_URL'].includes(key)) delete clean[key];
  return clean;
}

function lastResult(text) {
  let result = null;
  for (const line of String(text || '').split(/\r?\n/)) {
    try {
      const value = JSON.parse(line);
      if (value?.event === 'result' && typeof value.state === 'string') result = value;
    } catch {}
  }
  return result;
}

// Synchronous on purpose: Chromium must not have opened its profile yet.
function runProfilePhase({ fs, path, spawnSync, python, root, stateRoot, env = process.env }) {
  try {
    if (!python || !root || !profilePhaseNeeded(journalState({ fs, path, stateRoot }))) return null;
    const run = spawnSync(python, ['-I', '-B', path.join(root, ...SCRIPT), 'profile'], {
      cwd: root, env: childEnvironment(env), windowsHide: true, encoding: 'utf8',
      timeout: 20 * 60 * 1000, maxBuffer: 4 * 1024 * 1024,
    });
    return lastResult(run.stdout);
  } catch { return null; }
}

// Before the services start. onProgress receives { done, total } in bytes.
function runDataPhase({ spawn, path, python, root, withoutProfile = false, onProgress = () => {}, env = process.env }) {
  return new Promise((resolve) => {
    let output = '';
    let pending = '';
    let child;
    try {
      const args = ['-I', '-B', path.join(root, ...SCRIPT), 'data'];
      if (withoutProfile) args.push('--without-profile');
      child = spawn(python, args, { cwd: root, env: childEnvironment(env), windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] });
    } catch { resolve(null); return; }
    child.stdout?.setEncoding?.('utf8');
    child.stdout?.on('data', (chunk) => {
      output += chunk;
      pending += chunk;
      const lines = pending.split(/\r?\n/);
      pending = lines.pop();
      for (const line of lines) {
        try {
          const value = JSON.parse(line);
          if (value?.event === 'progress') onProgress({ done: Number(value.done) || 0, total: Number(value.total) || 0 });
        } catch {}
      }
    });
    child.once('error', () => resolve(null));
    child.once('exit', () => resolve(lastResult(output)));
  });
}

// The helper died or could not write its journal. The move goes on where it
// stopped, so calling it once more is safe and usually enough.
function brokeOff(result) {
  return !result || result.state === 'error';
}

// Call this right before the services start. If the move is still unfinished
// then, it must never put old data over what the learner writes from now on.
function noteServicesStart({ fs, path, stateRoot }) {
  if (!dataPhaseNeeded(journalState({ fs, path, stateRoot }))) return false;
  try { fs.writeFileSync(path.join(stateRoot, ...WORK_FOLDER, STARTED_NOTE), ''); return true; } catch { return false; }
}

// What the startup screen does next after the data phase. The reason counts in
// every unfinished state: a move that has begun can be postponed as well.
function nextStep(result, { relaunched }) {
  if (!result || FINAL.has(result.state)) return 'continue';
  if (result.reason === 'profile_pending') return relaunched ? 'continue_without_profile' : 'relaunch';
  if (result.reason === 'previous_running') return 'previous_running';
  if (result.reason === 'file_in_use') return 'file_in_use';
  if (result.reason === 'not_enough_space') return 'no_space';
  return 'continue';
}

// The calm one-line note for the rest of the start, or null.
function resultNote(result, language) {
  const copy = words(language);
  if (brokeOff(result)) return copy.notMoved;
  if (!['done', 'partial'].includes(result.state)) return null;
  const version = typeof result.source_version === 'string' ? result.source_version.replace(/^\d{4}\.\d{1,2}\.\d{1,2}-/, '').replace(/[^\w.-]/g, '').slice(0, 40) : '';
  const recordsMissing = Array.isArray(result.failed) && RECORDS.some(item => result.failed.includes(item));
  const lines = [recordsMissing ? copy.notMoved : result.state === 'partial' ? copy.partial : version ? fill(copy.done, { version }) : copy.doneAny];
  const reenter = Array.isArray(result.reenter) ? result.reenter : [];
  if (reenter.includes('model_connection')) lines.push(copy.reconnect);
  if (reenter.some(item => item !== 'model_connection')) lines.push(copy.reenter);
  return lines.join(' ');
}

function movingCopy(language, progress) {
  const copy = words(language);
  const note = progress && progress.total > 0
    ? `${copy.movingNote} ${fill(copy.progress, { done: size(progress.done), total: size(progress.total) })}`
    : copy.movingNote;
  return { starting: copy.moving, noteStarting: note };
}

module.exports = { WORDS, FINAL, RELAUNCH_FLAG, journalState, profilePhaseNeeded, dataPhaseNeeded, runProfilePhase, runDataPhase, brokeOff, noteServicesStart, nextStep, resultNote, movingCopy, size, lastResult };
