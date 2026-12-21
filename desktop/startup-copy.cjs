'use strict';

// Learner-facing startup, close and tray wording in Chinese, English and
// Japanese. Pure data and functions: no Electron, file or network access, so
// the main process, the tests and the support text all share one source.
// Nothing here repeats a raw error, a path outside the install, or a token.

const LANGUAGES = Object.freeze(['zh', 'en', 'ja']);

const SERVICE_NAMES = Object.freeze({
  zh: { portal: '服务门户', deeptutor_api: '学习引擎', deeptutor_ui: '学习界面', openmaic: '互动课堂', renderer: '文档渲染', harness: '工作区智能体' },
  en: { portal: 'service portal', deeptutor_api: 'learning engine', deeptutor_ui: 'learning interface', openmaic: 'interactive classroom', renderer: 'document renderer', harness: 'workspace agent' },
  ja: { portal: 'サービス窓口', deeptutor_api: '学習エンジン', deeptutor_ui: '学習画面', openmaic: '対話型教室', renderer: '文書の描画', harness: 'ワークスペースのエージェント' },
});

// Static splash text. Keys match data-i18n attributes in starting.html.
const SPLASH = Object.freeze({
  zh: {
    edition: '为好奇心留一片空间', eyebrow: '让学习，持续发生', tagline: '让好奇，继续生长。',
    intro1: '从阅读到理解，从提问到探索。', intro2: '你的下一段学习，即将开始。', artCaption: '阅读 · 提问 · 探索',
    cardLabel: '启动状态', progressLabel: 'DeepSteam 启动进度', checklistLabel: '正在准备的部分',
    footerMark: '为你的下一个想法而来', retry: '重试启动', logs: '查看启动日志', copy: '复制详情', copied: '已复制',
    copyFailed: '未能复制，请改用“查看启动日志”。', logsFailed: '未能打开日志文件夹。请重新打开应用后再试。',
    starting: '正在准备学习服务……', opening: '学习服务已就绪，正在打开学习界面……',
    'error-services': '本机学习服务未能完成启动。', 'error-page': '本机服务已启动，学习页面未能打开。', 'error-cleanup': '上次启动尚未完成清理，请重试。',
    noteStarting: '准备完成后会自动进入。你的工作区、课程与学习记录会保留。',
    noteFailed: '已有学习记录和模型设置已保留。可以重试，或查看启动日志。',
    slow: '这次启动比平时久一些。安装或更新后的第一次启动可能需要几分钟，请稍候。',
    phaseStarting: '准备中', phaseOpening: '即将进入', phaseFailed: '需要重试', ready: '已就绪',
    svc_engine: '学习引擎', svc_harness: '工作区智能体', svc_classroom: '互动课堂', svc_renderer: '文档渲染', svc_interface: '学习界面', svc_portal: '服务门户', svc_page: '打开学习空间', svc_page_detail: '全部就绪后进入',
    tips: ['从一份资料开始，连起阅读、提问与理解。', '保留每一次练习，下一次从上次的地方继续。', '模型与接口设置，仍可在应用内自由调整。'],
    details: { engine: ['恢复对话与学习记录', '检查知识库与精通路径', '载入模型与工具设置'], harness: ['载入工作区与本地工具', '核对文件访问范围'], classroom: ['准备课堂场景与讲稿生成'], renderer: ['准备 PDF、幻灯片与公式渲染'], interface: ['启动学习界面'], portal: ['连通各项服务'] },
  },
  en: {
    edition: 'Room for curiosity', eyebrow: 'Keep learning going', tagline: 'Let curiosity keep growing.',
    intro1: 'From reading to understanding, from questions to exploration.', intro2: 'Your next session is about to begin.', artCaption: 'Read · Ask · Explore',
    cardLabel: 'Startup status', progressLabel: 'DeepSteam startup progress', checklistLabel: 'Parts being prepared',
    footerMark: 'Here for your next idea', retry: 'Try again', logs: 'Open startup logs', copy: 'Copy details', copied: 'Copied',
    copyFailed: 'Could not copy. Use "Open startup logs" instead.', logsFailed: 'Could not open the log folder. Reopen the app and try again.',
    starting: 'Preparing your learning services…', opening: 'Services are ready. Opening your learning space…',
    'error-services': 'The learning services did not finish starting.', 'error-page': 'The services are running, but the learning page did not open.', 'error-cleanup': 'The previous start is still being cleaned up.',
    noteStarting: 'DeepSteam opens automatically when everything is ready. Your workspaces, courses and records are kept.',
    noteFailed: 'Your learning records and model settings are kept. You can try again or open the startup logs.',
    slow: 'This start is taking longer than usual. The first start after installing or updating can take a few minutes.',
    phaseStarting: 'Preparing', phaseOpening: 'Almost there', phaseFailed: 'Needs a retry', ready: 'Ready',
    svc_engine: 'Learning engine', svc_harness: 'Workspace agent', svc_classroom: 'Classroom', svc_renderer: 'Document renderer', svc_interface: 'Learning interface', svc_portal: 'Service portal', svc_page: 'Open your learning space', svc_page_detail: 'Opens when everything is ready',
    tips: ['Start from one document and connect reading, questions and understanding.', 'Every practice is kept, so next time you continue where you left off.', 'Model and API settings can be changed inside the app at any time.'],
    details: { engine: ['Restoring chats and records', 'Checking knowledge bases', 'Loading model and tool settings'], harness: ['Loading workspaces and tools', 'Checking folder access'], classroom: ['Preparing classroom scenes'], renderer: ['Preparing PDF, slides and formulas'], interface: ['Starting the interface'], portal: ['Connecting the services'] },
  },
  ja: {
    edition: '好奇心のための場所', eyebrow: '学びを、続けよう', tagline: '好奇心を、育て続ける。',
    intro1: '読むことから理解へ、問いから探究へ。', intro2: '次の学習がまもなく始まります。', artCaption: '読む · 問う · 探る',
    cardLabel: '起動の状態', progressLabel: 'DeepSteam の起動の進み具合', checklistLabel: '準備中の項目',
    footerMark: '次のアイデアのために', retry: 'もう一度試す', logs: '起動ログを開く', copy: '詳細をコピー', copied: 'コピーしました',
    copyFailed: 'コピーできませんでした。「起動ログを開く」をご利用ください。', logsFailed: 'ログのフォルダーを開けませんでした。アプリを開き直してからお試しください。',
    starting: '学習サービスを準備しています…', opening: '準備ができました。学習画面を開いています…',
    'error-services': '学習サービスの起動が完了しませんでした。', 'error-page': 'サービスは動いていますが、学習画面を開けませんでした。', 'error-cleanup': '前回の起動の後片付けがまだ終わっていません。',
    noteStarting: '準備が整うと自動で開きます。ワークスペース、コース、学習記録はそのまま残ります。',
    noteFailed: '学習記録とモデルの設定は残っています。もう一度試すか、起動ログを開いてください。',
    slow: 'いつもより起動に時間がかかっています。インストールや更新の直後は数分かかることがあります。',
    phaseStarting: '準備中', phaseOpening: 'まもなく開きます', phaseFailed: '再試行が必要です', ready: '準備完了',
    svc_engine: '学習エンジン', svc_harness: 'ワークスペースのエージェント', svc_classroom: '対話型教室', svc_renderer: '文書の描画', svc_interface: '学習画面', svc_portal: 'サービス窓口', svc_page: '学習スペースを開く', svc_page_detail: 'すべて整ったら開きます',
    tips: ['一つの資料から、読む・問う・理解するをつなげましょう。', '練習はすべて残るので、次回は続きから始められます。', 'モデルと API の設定は、アプリ内でいつでも変更できます。'],
    details: { engine: ['会話と学習記録を復元中', 'ナレッジベースを確認中', 'モデルとツールの設定を読み込み中'], harness: ['ワークスペースとツールを読み込み中', 'フォルダーのアクセス範囲を確認中'], classroom: ['教室の場面を準備中'], renderer: ['PDF・スライド・数式の描画を準備中'], interface: ['学習画面を起動中'], portal: ['各サービスを接続中'] },
  },
});

const FAILURES = Object.freeze({
  zh: {
    kept: '学习记录、工作区与模型设置都已保留。',
    port_in_use: { title: '有端口被其他程序占用', cause: '{services} 需要的端口 {ports} 正在被{holder}使用。', fix_deepsteam: '先在任务栏托盘中退出之前的 DeepSteam（或重启电脑），然后点“重试启动”。', fix_other: '关闭{holder}，或重启电脑，然后点“重试启动”。' },
    holder_deepsteam: '之前未退出的 DeepSteam', holder_named: '“{name}”', holder_unknown: '另一个程序',
    service_exited: { title: '{services}在启动时停止了', cause: '这通常是一次性的问题。', fix: '点“重试启动”。如果再次出现，请点“复制详情”发给支持人员。' },
    service_start_failed: { title: '学习服务未能启动', cause: '{services}没有启动。', fix: '点“重试启动”。如果再次出现，请点“复制详情”发给支持人员。' },
    timeout: { title: '启动用时超过预期', cause: '{services}没有在预定时间内就绪。', fix: '点“重试启动”。安装或更新后的第一次启动可能需要几分钟；重启电脑通常也有帮助。' },
    missing_runtime: { title: '缺少程序文件', cause: '找不到 {file}。安全软件有时会把它隔离。', fix: '在安全软件中恢复该文件，或重新运行 DeepSteam 安装程序进行修复。' },
    permission_denied: { title: 'DeepSteam 无法写入数据文件夹', cause: '数据文件夹被设为只读，或当前用户没有写入权限。', fix: '确认数据文件夹可写（不要放在受保护或正在同步的文件夹中），然后点“重试启动”。' },
    file_locked: { title: '有文件正被其他程序占用', cause: '安全软件或其他程序锁定了 DeepSteam 的文件。', fix: '稍等片刻后点“重试启动”。如果反复出现，请在安全软件中把 DeepSteam 文件夹加入例外。' },
    disk_full: { title: '磁盘空间不足', cause: 'DeepSteam 无法写入新的文件。', fix: '清理一些磁盘空间后点“重试启动”。' },
    lifecycle_busy: { title: '上一次会话仍在收尾', cause: 'DeepSteam 正在停止上次启动的服务。', fix: '等几秒后点“重试启动”。' },
    unknown: { title: '学习服务未能启动', cause: '启动没有完成。', fix: '点“重试启动”。如果再次出现，请点“复制详情”发给支持人员。' },
    page: { title: '学习页面未能打开', cause: '本机服务已在运行，但页面没有加载完成。', fix: '点“重试启动”。' },
    cleanup: { title: '上次启动尚未清理完成', cause: '为避免重复启动服务，DeepSteam 先停在这里。', fix: '稍等片刻后点“重试启动”。' },
    boot_install: { title: '找不到 DeepSteam 的安装文件', cause: '安装文件夹不完整，或程序被移动了位置。', fix: '重新运行 DeepSteam 安装程序进行修复。' },
    boot_storage: { title: 'DeepSteam 无法使用数据文件夹', cause: '数据文件夹无法创建或写入。', fix: '确认数据文件夹所在的磁盘已连接且可写，然后点“重试启动”。' },
  },
  en: {
    kept: 'Your learning records, workspaces and model settings are kept.',
    port_in_use: { title: 'A port is being used by another program', cause: 'The {services} cannot use port {ports} because {holder} is using it.', fix_deepsteam: 'Quit the earlier DeepSteam from the tray icon (or restart your PC), then choose Try again.', fix_other: 'Close {holder} or restart your PC, then choose Try again.' },
    holder_deepsteam: 'an earlier DeepSteam that is still running', holder_named: '"{name}"', holder_unknown: 'another program',
    service_exited: { title: 'The {services} stopped while starting', cause: 'This is usually a one-time problem.', fix: 'Choose Try again. If it happens again, choose Copy details and send them to support.' },
    service_start_failed: { title: 'The learning services could not start', cause: 'The {services} did not start.', fix: 'Choose Try again. If it happens again, choose Copy details and send them to support.' },
    timeout: { title: 'Starting took longer than expected', cause: 'The {services} did not become ready in time.', fix: 'Choose Try again. The first start after installing or updating can take a few minutes; restarting your PC also helps.' },
    missing_runtime: { title: 'A program file is missing', cause: '{file} could not be found. Security software sometimes moves it to quarantine.', fix: 'Restore the file in your security software, or run the DeepSteam installer again to repair it.' },
    permission_denied: { title: 'DeepSteam cannot write to its data folder', cause: 'The data folder is read-only or your account cannot write to it.', fix: 'Make sure the data folder is writable (not a protected or syncing folder), then choose Try again.' },
    file_locked: { title: 'A file is in use by another program', cause: 'Security software or another program is locking a DeepSteam file.', fix: 'Wait a moment and choose Try again. If it keeps happening, add the DeepSteam folder to your security software\'s exclusions.' },
    disk_full: { title: 'The disk is full', cause: 'DeepSteam cannot write new files.', fix: 'Free some disk space, then choose Try again.' },
    lifecycle_busy: { title: 'The previous session is still closing', cause: 'DeepSteam is stopping the services from the last start.', fix: 'Wait a few seconds, then choose Try again.' },
    unknown: { title: 'The learning services could not start', cause: 'Startup did not finish.', fix: 'Choose Try again. If it happens again, choose Copy details and send them to support.' },
    page: { title: 'The learning page did not open', cause: 'The services are running, but the page did not finish loading.', fix: 'Choose Try again.' },
    cleanup: { title: 'The previous start is not cleaned up yet', cause: 'DeepSteam paused here so that no service is started twice.', fix: 'Wait a moment, then choose Try again.' },
    boot_install: { title: 'DeepSteam\'s program files were not found', cause: 'The install folder is incomplete or the program was moved.', fix: 'Run the DeepSteam installer again to repair it.' },
    boot_storage: { title: 'DeepSteam cannot use its data folder', cause: 'The data folder could not be created or written.', fix: 'Make sure the drive with the data folder is connected and writable, then choose Try again.' },
  },
  ja: {
    kept: '学習記録、ワークスペース、モデルの設定は残っています。',
    port_in_use: { title: 'ポートが別のプログラムに使われています', cause: '{services}に必要なポート {ports} を{holder}が使っています。', fix_deepsteam: 'タスクトレイから以前の DeepSteam を終了する（または PC を再起動する）と、「もう一度試す」で起動できます。', fix_other: '{holder}を閉じるか PC を再起動してから、「もう一度試す」を選んでください。' },
    holder_deepsteam: '終了していない以前の DeepSteam', holder_named: '「{name}」', holder_unknown: '別のプログラム',
    service_exited: { title: '{services}が起動中に止まりました', cause: 'たいていは一度きりの問題です。', fix: '「もう一度試す」を選んでください。繰り返す場合は「詳細をコピー」でサポートに送ってください。' },
    service_start_failed: { title: '学習サービスを起動できませんでした', cause: '{services}が起動しませんでした。', fix: '「もう一度試す」を選んでください。繰り返す場合は「詳細をコピー」でサポートに送ってください。' },
    timeout: { title: '起動に予想より時間がかかりました', cause: '{services}が時間内に準備できませんでした。', fix: '「もう一度試す」を選んでください。インストールや更新の直後は数分かかることがあります。PC の再起動も有効です。' },
    missing_runtime: { title: 'プログラムのファイルが見つかりません', cause: '{file} が見つかりません。セキュリティソフトが隔離していることがあります。', fix: 'セキュリティソフトでファイルを復元するか、DeepSteam のインストーラーをもう一度実行して修復してください。' },
    permission_denied: { title: 'データフォルダーに書き込めません', cause: 'データフォルダーが読み取り専用か、書き込む権限がありません。', fix: 'データフォルダーに書き込めること（保護・同期中のフォルダーでないこと）を確認し、「もう一度試す」を選んでください。' },
    file_locked: { title: 'ファイルが別のプログラムに使われています', cause: 'セキュリティソフトなどが DeepSteam のファイルをロックしています。', fix: '少し待ってから「もう一度試す」を選んでください。繰り返す場合は、DeepSteam のフォルダーをセキュリティソフトの除外に加えてください。' },
    disk_full: { title: 'ディスクの空きが足りません', cause: 'DeepSteam が新しいファイルを書き込めません。', fix: '空き容量を増やしてから「もう一度試す」を選んでください。' },
    lifecycle_busy: { title: '前回のセッションを終了しています', cause: 'DeepSteam が前回起動したサービスを止めています。', fix: '数秒待ってから「もう一度試す」を選んでください。' },
    unknown: { title: '学習サービスを起動できませんでした', cause: '起動が完了しませんでした。', fix: '「もう一度試す」を選んでください。繰り返す場合は「詳細をコピー」でサポートに送ってください。' },
    page: { title: '学習画面を開けませんでした', cause: 'サービスは動いていますが、画面の読み込みが終わりませんでした。', fix: '「もう一度試す」を選んでください。' },
    cleanup: { title: '前回の起動の後片付けが終わっていません', cause: 'サービスを二重に起動しないよう、ここで止めています。', fix: '少し待ってから「もう一度試す」を選んでください。' },
    boot_install: { title: 'DeepSteam のプログラムが見つかりません', cause: 'インストール先が不完全か、プログラムが移動されました。', fix: 'DeepSteam のインストーラーをもう一度実行して修復してください。' },
    boot_storage: { title: 'データフォルダーを使えません', cause: 'データフォルダーを作成または書き込みできませんでした。', fix: 'データフォルダーのあるドライブが接続され、書き込めることを確認してから、「もう一度試す」を選んでください。' },
  },
});

const SHELL = Object.freeze({
  zh: {
    trayTooltip: 'DeepSteam · 后台任务继续运行', trayOpen: '打开 DeepSteam', trayQuit: '退出并停止服务', trayKeep: '关闭窗口时在后台继续运行',
    closeTitle: '关闭 DeepSteam', closeMessage: '关闭窗口后，DeepSteam 要做什么？',
    closeDetail: '在后台运行时，正在进行的任务会继续，下次打开会更快。退出会停止本机学习服务；未完成的对话下次打开时可以继续。之后可以在任务栏托盘菜单中更改。',
    closeKeep: '在后台继续运行', closeQuit: '退出 DeepSteam', closeCancel: '取消',
    pageErrorTitle: 'DeepSteam', pageErrorBody: '本机页面未能打开。学习记录和模型设置都已保留，请重新打开应用。',
  },
  en: {
    trayTooltip: 'DeepSteam · running in the background', trayOpen: 'Open DeepSteam', trayQuit: 'Quit and stop services', trayKeep: 'Keep running in the background when the window closes',
    closeTitle: 'Close DeepSteam', closeMessage: 'What should DeepSteam do when you close the window?',
    closeDetail: 'In the background, running tasks continue and DeepSteam opens faster next time. Quitting stops the local learning services; an unfinished chat can be continued next time. You can change this later from the tray icon menu.',
    closeKeep: 'Keep running in background', closeQuit: 'Quit DeepSteam', closeCancel: 'Cancel',
    pageErrorTitle: 'DeepSteam', pageErrorBody: 'The local page could not open. Your records and model settings are kept. Please reopen the app.',
  },
  ja: {
    trayTooltip: 'DeepSteam · バックグラウンドで実行中', trayOpen: 'DeepSteam を開く', trayQuit: '終了してサービスを停止', trayKeep: 'ウィンドウを閉じてもバックグラウンドで実行する',
    closeTitle: 'DeepSteam を閉じる', closeMessage: 'ウィンドウを閉じたとき、DeepSteam をどうしますか？',
    closeDetail: 'バックグラウンドでは実行中のタスクが続き、次回はすぐに開きます。終了すると学習サービスを停止します。途中の会話は次回続けられます。この設定はあとでタスクトレイのメニューから変更できます。',
    closeKeep: 'バックグラウンドで実行', closeQuit: 'DeepSteam を終了', closeCancel: 'キャンセル',
    pageErrorTitle: 'DeepSteam', pageErrorBody: '画面を開けませんでした。学習記録とモデルの設定は残っています。アプリを開き直してください。',
  },
});

function normalizeLanguage(value) {
  if (typeof value !== 'string') return null;
  const code = value.trim().toLowerCase().replaceAll('_', '-');
  if (code === 'zh' || code.startsWith('zh-') || code === 'chinese') return 'zh';
  if (code === 'ja' || code.startsWith('ja-') || code === 'japanese') return 'ja';
  if (code === 'en' || code.startsWith('en-') || code === 'english') return 'en';
  return null;
}

// The language the learner chose in the app wins (interface.json, en/zh).
// Before any choice exists, follow the Windows display language, which is
// also how a first run greets a Japanese, Chinese or English desktop.
function detectLanguage({ saved, system = [], fallback = 'en' } = {}) {
  const chosen = saved && typeof saved === 'object' ? normalizeLanguage(saved.language) : null;
  if (chosen) return chosen;
  for (const item of Array.isArray(system) ? system : []) {
    const value = normalizeLanguage(item);
    if (value) return value;
  }
  return LANGUAGES.includes(fallback) ? fallback : 'en';
}

function fill(template, values) {
  return template.replace(/\{(\w+)\}/g, (_match, key) => (values[key] ?? ''));
}

function joinNames(names, language) {
  if (!names.length) return '';
  if (language === 'en') return names.length === 1 ? names[0] : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`;
  return names.join(language === 'ja' ? '・' : '、');
}

const FAILURE_KINDS = new Set(['port_in_use', 'service_exited', 'service_start_failed', 'timeout', 'missing_runtime', 'permission_denied', 'file_locked', 'disk_full', 'lifecycle_busy', 'unknown', 'page', 'cleanup', 'boot_install', 'boot_storage']);

// report is already validated by the main process. Returns plain strings only.
function describeFailure(report, language) {
  const lang = LANGUAGES.includes(language) ? language : 'en';
  const copy = FAILURES[lang];
  const reason = FAILURE_KINDS.has(report?.reason) ? report.reason : 'unknown';
  const services = Array.isArray(report?.services) ? report.services : [];
  const names = [...new Set(services.map(item => SERVICE_NAMES[lang][item.service]).filter(Boolean))];
  const serviceText = joinNames(names, lang) || SERVICE_NAMES[lang].portal;
  const ports = [...new Set(services.map(item => item.port).filter(Number.isInteger))].join(', ');
  const entry = copy[reason];
  if (reason === 'port_in_use') {
    const held = services.find(item => item.holder_kind) || {};
    const holder = held.holder_kind === 'deepsteam' ? copy.holder_deepsteam
      : held.holder ? fill(copy.holder_named, { name: held.holder }) : copy.holder_unknown;
    return { title: entry.title, cause: fill(entry.cause, { services: serviceText, ports, holder }),
      fix: held.holder_kind === 'deepsteam' ? entry.fix_deepsteam : fill(entry.fix_other, { holder }), kept: copy.kept };
  }
  const values = { services: serviceText, file: report?.file || 'DeepSteam' };
  const title = fill(entry.title, values);
  return { title: lang === 'en' ? title.charAt(0).toUpperCase() + title.slice(1) : title,
    cause: fill(entry.cause, values), fix: entry.fix, kept: copy.kept };
}

function splashCopy(language) {
  return SPLASH[LANGUAGES.includes(language) ? language : 'en'];
}

function shellCopy(language) {
  return SHELL[LANGUAGES.includes(language) ? language : 'en'];
}

module.exports = { LANGUAGES, SERVICE_NAMES, SPLASH, FAILURES, SHELL, normalizeLanguage, detectLanguage, describeFailure, splashCopy, shellCopy };
