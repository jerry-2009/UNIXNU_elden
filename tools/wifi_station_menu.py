"""Enable the existing Bluetooth runtime on an explicitly qualified station image."""
import tomllib

from battery_boot import arguments


def with_bluetooth(template, qualification, *, pd_charge=False, persist_mode='none', w1_rtc_pen=False, w2_motion=False, w2_motion_cal=False, w3_camera_wake=False, w4_haptics=False):
    if not qualification or not all(qualification.get(key) is True for key in (
        'station_trial', 'wifi_battery_runtime_trial', 'sideband_pins_trial',
    )):
        raise ValueError('Bluetooth coexistence requires the station and board power profile')
    menu = tomllib.loads(template)
    primary = menu['entry'][0]
    args = primary['args']
    old = arguments(args)
    if old.get('ewt') != '1' or old.get('epd') != '0' or old.get('elden-ucsi-pdos') != '1':
        raise ValueError('Bluetooth coexistence requires the radio-only station menu')
    if 'elden-wcn-power' in old:
        raise ValueError('Unexpected existing Bluetooth mode')

    omit = {'epd', 'elden-ucsi-pdos'}
    tokens = [token for token in args.split() if token.partition('=')[0] not in omit]
    expected = {key: value for key, value in old.items() if key not in omit}
    extra_tokens = ['elden-wcn-power=4']
    expected['elden-wcn-power'] = '4'
    if pd_charge:
        extra_tokens.append('ep2')
        expected['ep2'] = '1'
    if persist_mode != 'none':
        if not qualification.get('persistent_data_store') or not qualification.get('expanded_data'):
            raise ValueError('Persistent Data boot mode requires qualified 2GiB persistent_data_store kernel')
        if 'elden-disable-unported-services' not in tokens:
            raise ValueError('Expected elden-disable-unported-services token for edus compaction')
        tokens = ['edus' if t == 'elden-disable-unported-services' else t for t in tokens]
        expected.pop('elden-disable-unported-services')
        expected['edus'] = '1'
        if persist_mode == 'survey':
            extra_tokens += ['sdp=1']
            expected['sdp'] = '1'
        elif persist_mode == 'init':
            extra_tokens += ['sdp=2', 'edw', 'edi', 'edb']
            expected.update({'sdp': '2', 'edw': '1', 'edi': '1', 'edb': '1'})
        elif persist_mode == 'resume':
            extra_tokens += ['sdp=2', 'edw']
            expected.update({'sdp': '2', 'edw': '1'})
        else:
            raise ValueError('Unsupported persist_mode: ' + str(persist_mode))
    if w1_rtc_pen:
        extra_tokens += ['ert=1', 'epn=1']
        expected.update({'ert': '1', 'epn': '1'})
    if w2_motion_cal:
        extra_tokens += ['emo=2']
        expected.update({'emo': '2'})
    elif w2_motion:
        extra_tokens += ['emo=1']
        expected.update({'emo': '1'})
    if w3_camera_wake:
        extra_tokens += ['eca=1', 'etw=1']
        expected.update({'eca': '1', 'etw': '1'})
    if w4_haptics:
        extra_tokens += ['eha=1']
        expected.update({'eha': '1'})
    new_args = ' '.join([*tokens, *extra_tokens])
    if w4_haptics or (w3_camera_wake and len(new_args.replace('@SESSION@', '0' * 16).encode()) > 1023):
        # Per Stage 5 W3/W4 blueprint: drop non-essential telemetry elden-power-votes (saves 18 B, keeps boot-args well under 1023 B)
        tokens = [t for t in tokens if t.partition('=')[0] != 'elden-power-votes']
        expected.pop('elden-power-votes', None)
        new_args = ' '.join([*tokens, *extra_tokens])
    if arguments(new_args) != expected:
        raise ValueError('Unrelated station boot arguments changed')
    if len(new_args.replace('@SESSION@', '0' * 16).encode()) > 1023:
        raise ValueError('Coexistence entry exceeds the XNU boot argument buffer')

    if w4_haptics and persist_mode != 'none':
        title = f'Wi-Fi+BT+PersistData({persist_mode})+W4HapticsP0 - TEST'
    elif w4_haptics:
        title = 'Wi-Fi+BT+W4HapticsP0 - TEST'
    elif w3_camera_wake and persist_mode != 'none':
        title = f'Wi-Fi+BT+PersistData({persist_mode})+W3CamWake - TEST'
    elif w3_camera_wake:
        title = 'Wi-Fi+BT+W3CamWake - TEST'
    elif w2_motion and persist_mode != 'none':
        title = f'Wi-Fi+BT+PersistData({persist_mode})+W2Motion - TEST'
    elif w2_motion:
        title = 'Wi-Fi+BT+W2Motion - TEST'
    elif persist_mode != 'none':
        title = f'Wi-Fi+BT+PersistData({persist_mode}) - TEST'
    elif pd_charge:
        title = 'Wi-Fi SM8750 WPA2 + PD 9V Charge + USB - TEST'
    else:
        title = 'Wi-Fi SM8750 WPA2 + Bluetooth and data + USB - TEST'
    old_args_line = f'args = "{args}"'
    old_title_line = f'title = "{primary["title"]}"'
    if template.count(old_args_line) != 1 or template.count(old_title_line) != 1:
        raise ValueError('Ambiguous station menu entry')
    updated = template.replace(old_args_line, f'args = "{new_args}"', 1)
    updated = updated.replace(old_title_line, f'title = "{title}"', 1)
    primary.update(args=new_args, title=title)
    if tomllib.loads(updated) != menu:
        raise ValueError('Coexistence changed the fallback or menu policy')
    return updated
