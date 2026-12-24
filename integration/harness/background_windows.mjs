/** DeepSteam 2026-12-21. A narrower, per-turn grant for native CUA.
 * This limits the driver surface. A GUI app can still show its own dialogs,
 * and a separate full filesystem/command grant remains independent.
 */
const prefix = 'cua_driver_native__';
const target = ['pid', 'window_id'];
const element = [...target, 'element_token'];
const operations = new Map([
  ['list_windows', [[], ['pid','on_screen_only'], 'List windows. Filter by pid when known.']],
  ['get_window_state', [[...target,'include_screenshot'], ['include_accessibility_tree'],
    'Read the accessibility tree of one window. Set include_screenshot=false.']],
  ['click', [[...element,'delivery_mode'], [], 'Invoke one observed control using background delivery. Verify the effect.']],
  ['type_text', [[...element,'delivery_mode','text'], [], 'Send text to one observed control in the background.']],
  ['set_value', [[...element,'value'], [], 'Set one observed control through UI Automation (UIA).']]
]);
export const backgroundGuidance = 'Background window actions only. Use list_windows, then get_window_state with pid, window_id, include_screenshot=false and include_accessibility_tree=true. Before each action obtain a new snapshot. Use its same pid and window_id, and the element_token of its control: <snapshot_id>:N for row [N]. Use delivery_mode="background" for click or type_text. Use set_value only to replace a value. Verify the change by reading the window or artifact. Stop if unsupported. Never retry via the foreground, clipboard, shell or another tool.';
// With the whole grant. The driver offers 57 tools, whose definitions alone take some
// 22,000 tokens of every request: more than a small model has left. Left out are those that
// record the screen, install a program, end one, or take over the learner's own browser
// with its sign-ins, which the question on the card does not mention.
const whole = new Set(['list_apps', 'list_windows', 'get_window_state', 'get_desktop_state', 'get_screen_size', 'zoom',
  'verify_state', 'launch_app', 'bring_to_front', 'set_window_frame', 'invoke_menu', 'click', 'double_click', 'right_click',
  'drag', 'scroll', 'type_text', 'press_key', 'hotkey', 'set_value', 'clipboard_read', 'clipboard_write']);
const inner = new Set(['session', 'cursor_id', 'capture_id', 'capture_mode', 'coordinate_frame', 'display_only', 'full_output',
  'max_dimension', 'screenshot_out_file', 'tree_format', 'ui_tree_revision', 'verbose']);
export const wholeTool = name => name.startsWith(prefix) && whole.has(name.slice(prefix.length));
export function wholeSchema(tool) {
  const {properties = {}, ...rest} = tool.parameters;
  return {...tool, parameters: {...rest,
    properties: Object.fromEntries(Object.entries(properties).filter(([field]) => !inner.has(field)))}};
}
const operation = name => name.startsWith(prefix) && operations.get(name.slice(prefix.length));
export const backgroundTool = name => Boolean(operation(name));

// Give the model only fields the restricted execution path will accept.
// Never mutate the shared SDK schemas seen by other turns.
export function backgroundSchema(tool) {
  const [required, extra, description] = operation(tool.name);
  const properties = {};
  for (const field of [...required,...extra]) {
    const prop = tool.parameters.properties?.[field];
    if (prop) properties[field] = prop;
  }
  if (properties.delivery_mode) properties.delivery_mode = {type:'string',enum:['background']};
  if (properties.include_screenshot) properties.include_screenshot = {type:'boolean',enum:[false]};
  return {...tool,description,parameters:{type:'object',properties,required:[...required],additionalProperties:false}};
}

const positive = n => Number.isSafeInteger(n) && n>0;
/** The enabled controls of one reading, by the token that names them in an action. */
export function observedControls(elements) {
  const tokens = new Set(), editable = new Set();
  for (const item of Array.isArray(elements) ? elements : []) {
    const token = item?.element_token;
    if (typeof token!=='string' || !token || item.enabled===false || item.disabled===true) continue;
    tokens.add(token);
    // Custom-drawn editors can expose just their title and menu controls.
    // A window match alone is insufficient evidence of an editable target.
    if (/^(edit|text[ _-]?(box|area)|rich[ _-]?edit|document)$/i.test(item.role) &&
        !item.read_only && !item.is_read_only && !item.is_password) editable.add(token);
  }
  return {tokens,editable};
}
export const noTextControl = 'No accessible text entry control was observed. Do not guess a target or send keystrokes. For an authorized file task, read a known saved file separately and distinguish it from unsaved window content.';

// Check at admission AND after the serial queue. The previous action can
// consume the snapshot while another call is waiting.
export function backgroundError(name, args, snapshot) {
  const spec = operation(name);
  const denied = 'Only background window controls are authorized. Request a new window state and use the element_token of its control.';
  if (!spec || !args || typeof args!=='object' || Array.isArray(args)) return denied;
  const [required,extra] = spec;
  if (required.some(k => !Object.hasOwn(args,k)) ||
      Object.keys(args).some(k => !required.includes(k) && !extra.includes(k)) ||
      (Object.hasOwn(args,'pid') && !positive(args.pid))) return denied;
  const action = name.slice(prefix.length);
  if (action==='list_windows')
    return Object.hasOwn(args,'on_screen_only') && typeof args.on_screen_only!=='boolean' ? denied : undefined;
  if (!positive(args.window_id)) return denied;
  if (action==='get_window_state')
    return args.include_screenshot===false &&
      (!Object.hasOwn(args,'include_accessibility_tree') || args.include_accessibility_tree===true)
      ? undefined : 'Read only the target accessibility tree. Set include_screenshot=false.';
  if (!snapshot || snapshot.pid!==args.pid || snapshot.window_id!==args.window_id ||
      !snapshot.tokens?.has(args.element_token)) return denied;
  if ((action==='set_value' || action==='type_text') && !snapshot.editable?.has(args.element_token))
    return snapshot.editable?.size ? 'Choose an observed editable text control.' : noTextControl;
  if (action==='set_value') return typeof args.value==='string' ? undefined : denied;
  if (args.delivery_mode!=='background' || (action==='type_text' && typeof args.text!=='string')) return denied;
}
