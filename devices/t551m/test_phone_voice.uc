// ucode test with a fake command runner. Never opens AT or calls ModemManager.
'use strict';
let commands = [], rc = 0;
let voice = loadfile(ARGV[0], { raw_mode: true })()({
    sh: function(command) {
        push(commands, command);
        return `mock result\n__E5_VOICE_RC__${rc}\n`;
    }
});
function check(condition, message) { if (!condition) die(message); }
for (let tone in [ '', '12', 'a', '; reboot', '\n', null, 2 ]) {
    check(!voice.dtmf('12', tone).ok, 'Invalid tone accepted');
}
for (let id in [ null, '', '12;reboot', 'x', '../12' ])
    check(!voice.dtmf(id, '1').ok, 'Invalid call accepted');
check(length(commands) == 0, 'Invalid input reached the command runner');
for (let tone in [ '0', '1', '9', '*', '#' ]) {
    check(voice.dtmf('12', tone).ok, 'Valid tone failed');
    let command = commands[length(commands) - 1];
    check(index(command, "-o '/org/freedesktop/ModemManager1/Call/12'") >= 0, 'Wrong call target');
    check(index(command, `--send-dtmf='${tone}'`) >= 0, 'Tone was not safely quoted');
}
rc = 1;
let result = voice.dtmf('12', '#');
check(!result.ok && result.stage == 'dtmf', 'Failure was hidden');
check(length(commands) == 6, 'Tone was retried');

// Action results are scripted so the "call already ended" race can be replayed
// without a modem: the hangup fails, the follow-up live list decides.
function scripted(responses) {
    let ran = [];
    let a = loadfile(ARGV[0], { raw_mode: true })()({
        sh: function(command) { push(ran, command); return shift(responses) ?? `mock\n__E5_VOICE_RC__1\n`; }
    });
    return { api: a, ran };
}
function list_json(ids) {
    let calls = {};
    for (let i = 0; i < length(ids); i++)
        calls['/org/freedesktop/ModemManager1/Call/' + ids[i]] = { id: ids[i] };
    return sprintf('{"modem.voice.call":%J}\n__E5_VOICE_RC__0\n', calls);
}
let FAILED = 'error: failed\n__E5_VOICE_RC__1\n';
// Far end hung up first: mmcli fails on the stale index, the call is gone.
let race = scripted([ FAILED, list_json([ '7' ]) ]);
let r = race.api.action('12', 'hangup');
check(r.ok, 'Ended-call hangup was reported as failure');
check(length(race.ran) == 2 && index(race.ran[0], '--hangup') >= 0, 'Wrong commands');
// The call is still live: a real hangup failure must not be hidden.
let live = scripted([ FAILED, list_json([ '7', '12' ]) ]);
r = live.api.action('12', 'hangup');
check(!r.ok && r.stage == 'hangup' && index(r.error, 'failed') >= 0, 'Live failure was hidden');
// An unreadable list cannot prove the call ended; keep reporting the failure.
let blind = scripted([ FAILED, 'error: no modem\n__E5_VOICE_RC__1\n' ]);
r = blind.api.action('12', 'hangup');
check(!r.ok && r.stage == 'hangup', 'Unreadable list was treated as ended');
// Success must not cost a second mmcli round trip.
let ok = scripted([ 'Call hung up\n__E5_VOICE_RC__0\n' ]);
r = ok.api.action('12', 'hangup');
check(r.ok && length(ok.ran) == 1, 'Successful hangup re-read the call list');
print('DTMF validation, exact call targeting, quoting and no retry: PASS\n');
print('Hangup of an already-ended call succeeds once; live, unreadable and\nsuccessful cases keep their previous behaviour: PASS\n');
