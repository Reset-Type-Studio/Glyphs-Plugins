<?php
/*
RST Collab server file (relay). Copyright © 2026 Fernando Díaz & Reset Type Studio.
Free to use. Not to be modified or sold.

WHAT TO DO WITH THIS FILE: upload it to your website, anywhere, as it is (your hosting's file
manager or FTP). Then paste its address in Glyphs: RST Collab > Server > Set up a server.
There is nothing to configure and no database. To update it, upload the new file over this one.

What it does: it lets the people of one RST Collab session reach each other when they are not
on the same local network. It is a mailbox, nothing else.

Everybody in a session ("room") asks this script: "here is where I am and what I have to say;
what is there for me?". It keeps, per room, the last presence of each person and the messages
waiting for each person, and hands them out. Everything it keeps is encrypted by the plugins
with a key made from the session code, which never comes here: this script cannot read a
font, a name or a message. A room that nobody asks about goes away.

Who may use it: whoever has this server's key. The plugin made the key when it saved this
file and wrote its SHA-256 below (KEY); the key itself travels inside the invitations that the
people of your team send each other. A file without a key refuses everybody.

One request (POST, binary):
  a JSON header on the first line, then the blobs it announces, one after the other
    {"v":1, "app":"rstc4", "k": this server's key, "room": 32 hex, "me": my address,
     "p":   bytes of my presence blob (0: none this time, -1: I am leaving),
     "out": [[to, seq, bytes], ...]   messages, in order, each numbered by its sender per recipient
     "ack": {from: seq, ...}          what I have received so far: it can be thrown away
     "max": how many bytes of messages I take in one answer}
  the answer has the same shape:
    {"ok":true, "p": [[address, bytes, age in seconds], ...], "in": [[from, seq, bytes], ...],
     "more": true when there are messages left for the next request}
  {"v":1, "app":..., "k":..., "hello":true} only asks "do you take me?" (the plugin's Test button).
A GET with ?info says that the relay is there and how it is doing; a plain GET (somebody opened
the address in a browser) shows a short page.

So that nobody has to ask over and over, a request can wait: with "wait": seconds and
"since": the room's count it last saw (the answer's "tick"), the answer is held back until
something happens in the room or a message arrives, or the time is up. A request that only
brings things says "quiet": true and gets a bare ok. "hb": true renews my presence as it is.

Its data goes to a folder of its own that it makes by itself: outside the website when the
hosting allows it, else next to this file (closed to visitors, and with a name nobody can guess).
*/

const KEY = '';                    // SHA-256 of this server's key. Written by the plugin when it saves the file; empty: nobody gets in
const REV = 2;                     // which relay.php this is: the plugin asks, and says when a newer file is needed
const APPS = ['rstc4' => '-4'];    // each generation of the plugin has rooms of its own
const VERSION = 1;
const MAX_ONLINE = 20;             // people at the same time, all sessions together. Each one keeps a request open: more than the hosting allows would bring the whole website down
const PRESENCE_AGE = 8;            // seconds a presence is handed out after it was last renewed
const ROOM_AGE = 900;              // seconds without a request after which a room is removed
const MAX_ROOMS = 300;
const MAX_PRESENCE = 16384;        // bytes of one presence blob
const MAX_PEOPLE = 60;             // presences kept per room
const MAX_INBOX = 400 * 1048576;   // bytes waiting for one person
const MAX_WAITING = 6000;          // messages waiting for one person
const MAX_ANSWER = 4 * 1048576;    // bytes of messages in one answer, at most
const MAX_WAIT = 20;               // seconds an answer is held back, at most
const LOOK_EVERY = 30000;          // microseconds between looks while an answer is held back

function answer($header, $blobs = '', $code = 200) {
    http_response_code($code);
    header('Content-Type: application/octet-stream');
    header('Cache-Control: no-store');
    header('X-Content-Type-Options: nosniff');
    echo json_encode($header), "\n", $blobs;
    exit;
}

function refuse($why, $code = 400) {
    answer(['ok' => false, 'why' => $why, 'rev' => REV], '', $code);
}

function bytes($text) {
    $text = trim((string)$text);
    $unit = strtolower(substr($text, -1));
    $number = (float)$text;
    if ($unit === 'g') return (int)($number * 1073741824);
    if ($unit === 'm') return (int)($number * 1048576);
    if ($unit === 'k') return (int)($number * 1024);
    return (int)$number;
}

function removeTree($path) {
    if (!is_dir($path)) { @unlink($path); return; }
    foreach (scandir($path) as $name) {
        if ($name === '.' || $name === '..') continue;
        removeTree("$path/$name");
    }
    @rmdir($path);
}

function put($path, $data) {
    $temp = $path . '.' . bin2hex(random_bytes(4)) . '.tmp';
    if (file_put_contents($temp, $data) !== strlen($data) || !rename($temp, $path)) {
        @unlink($temp);
        return false;
    }
    return true;
}

// Where the rooms are kept: the first of these places where a folder can be made and written.
// The name has a part nobody can guess (from KEY), and visitors are kept out of it where the
// web server obeys .htaccess; what is in it is encrypted anyway.
function dataFolder() {
    $name = 'rstcollab-data-' . substr(KEY, 0, 16);
    $places = [];
    $root = isset($_SERVER['DOCUMENT_ROOT']) ? rtrim((string)$_SERVER['DOCUMENT_ROOT'], '/') : '';
    if ($root !== '' && dirname($root) !== $root) $places[] = dirname($root);   // outside the website
    $places[] = __DIR__;                                                       // next to this file
    $places[] = rtrim(sys_get_temp_dir(), '/');
    foreach ($places as $place) {
        $folder = "$place/$name";
        if (!@is_dir($folder)) {
            if (!@mkdir($folder, 0700)) continue;
            @file_put_contents("$folder/.htaccess", "<IfModule mod_authz_core.c>\nRequire all denied\n</IfModule>\n<IfModule !mod_authz_core.c>\nDeny from all\n</IfModule>\n");
            @file_put_contents("$folder/index.html", '');
        }
        if (@is_writable($folder)) return $folder;
    }
    return null;
}

// How many people are here right now, all rooms together.
function online($rooms, $now) {
    $count = 0;
    if (!is_dir($rooms)) return 0;
    foreach (scandir($rooms) as $room) {
        if ($room[0] === '.' || !is_dir("$rooms/$room/p")) continue;
        foreach (scandir("$rooms/$room/p") as $name) {
            if ($name[0] === '.' || substr($name, -4) === '.tmp') continue;
            if ($now - (int)@filemtime("$rooms/$room/p/$name") <= PRESENCE_AGE) $count++;
        }
    }
    return $count;
}

$limit = min(bytes(ini_get('post_max_size')) ?: 8388608, 64 * 1048576);
$DATA = KEY === '' ? null : dataFolder();

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    if (isset($_GET['info'])) {
        answer(['ok' => true, 'service' => 'RST Collab relay', 'v' => VERSION, 'rev' => REV, 'post' => $limit,
                'php' => PHP_VERSION, 'setup' => KEY !== '', 'storage' => $DATA !== null, 'max' => MAX_ONLINE]);
    }
    header('Content-Type: text/html; charset=utf-8');
    header('Cache-Control: no-store');
    echo '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>RST Collab</title>',
         '<body style="font: 16px/1.5 -apple-system, sans-serif; max-width: 34em; margin: 4em auto; padding: 0 1.5em; color: #222">',
         '<h1 style="font-size: 1.3em">RST Collab server</h1>',
         '<p>This address is not a web page: it is where the people of an RST Collab session in Glyphs meet.</p>',
         '<p><b>Were you sent an invitation?</b> Copy the whole text you received and paste it in Glyphs: ',
         'the RST Collab palette, <i>Server</i>, the field next to <i>Join</i>.</p>';
    exit;
}

$body = file_get_contents('php://input');
$cut = strpos($body, "\n");
if ($cut === false || $cut > 262144) refuse('no header');
$head = json_decode(substr($body, 0, $cut), true);
if (!is_array($head) || !is_string($head['app'] ?? null) || !isset(APPS[$head['app']]) || ($head['v'] ?? 0) !== VERSION) refuse('not for me');
if (KEY === '') refuse('not set up', 503);
if (!hash_equals(KEY, hash('sha256', is_string($head['k'] ?? null) ? $head['k'] : ''))) refuse('no key', 403);
if ($DATA === null) refuse('no storage', 500);
if (($head['hello'] ?? false) === true) answer(['ok' => true, 'rev' => REV, 'post' => $limit]);
$room = (string)($head['room'] ?? '');
$me = (string)($head['me'] ?? '');
if (!preg_match('/^[0-9a-f]{32}$/', $room) || !preg_match('/^[0-9a-z]{8,40}$/', $me)) refuse('bad address');

$rooms = "$DATA/rooms";
$base = "$rooms/$room" . APPS[$head['app']];
if (!is_file("$base/p/$me") && ($head['p'] ?? 0) !== -1 && online($rooms, time()) >= MAX_ONLINE) refuse('full', 503);
if (!is_dir($base)) {
    if (!is_dir($rooms) && !@mkdir($rooms, 0700, true) && !is_dir($rooms)) refuse('no storage', 500);
    if (count(scandir($rooms)) - 2 >= MAX_ROOMS) refuse('full', 503);
    @mkdir("$base/p", 0700, true);
    @mkdir("$base/in", 0700, true);
}
@touch($base);

// my count: it goes up whenever something happens that I may be waiting for (somebody else
// moved, came or went; a message for me arrived). Never for what I do myself.
if (!is_dir("$base/t")) @mkdir("$base/t", 0700, true);
$tickFile = "$base/t/$me";
// Whoever asks has a count from the first request on, before they have said where they are:
// somebody who arrives in between is then told to them at once, not when their wait is up.
if (($head['p'] ?? 0) !== -1 && !is_file($tickFile)) @touch($tickFile);
$moved = false;      // my presence changed: everybody else is told
$written = [];       // the people I wrote to: they are told
function tick($file) {
    clearstatcache(true, $file);
    return (int)@filesize($file);
}
function nudge($file) {
    if (tick($file) > 1000000) @file_put_contents($file, '.');   // start over: only a change is looked for
    else @file_put_contents($file, '.', FILE_APPEND);
}

$offset = $cut + 1;
$total = strlen($body);
$take = function ($length) use (&$offset, $total, $body) {
    if (!is_int($length) || $length < 0 || $offset + $length > $total) refuse('short body');
    $blob = substr($body, $offset, $length);
    $offset += $length;
    return $blob;
};

// my presence
$p = $head['p'] ?? 0;
if ($p === -1) {
    @unlink("$base/p/$me");
    @unlink($tickFile);
    $moved = true;
} elseif (is_int($p) && $p > 0) {
    if ($p > MAX_PRESENCE) refuse('presence too large');
    $blob = $take($p);
    if (is_file("$base/p/$me") || count(scandir("$base/p")) - 2 < MAX_PEOPLE) put("$base/p/$me", $blob);
    $moved = true;
} elseif (($head['hb'] ?? false) === true) {
    @touch("$base/p/$me");   // still here, nothing new: nobody needs to be told
}

// what I send
$out = $head['out'] ?? [];
if (!is_array($out)) refuse('bad out');
$sizes = [];
foreach ($out as $item) {
    if (!is_array($item) || count($item) !== 3) refuse('bad out');
    [$to, $seq, $length] = $item;
    if (!is_string($to) || !preg_match('/^[0-9a-z]{8,40}$/', $to) || !is_int($seq) || $seq < 1 || $seq > 2000000000) refuse('bad out');
    $blob = $take($length);
    $inbox = "$base/in/$to";
    if (!is_dir($inbox)) @mkdir($inbox, 0700, true);
    if (!isset($sizes[$to])) {
        $bytes = 0; $count = 0;
        foreach (scandir($inbox) as $name) {
            if ($name[0] === '.') continue;
            $bytes += (int)@filesize("$inbox/$name"); $count++;
        }
        $sizes[$to] = [$bytes, $count];
    }
    if ($sizes[$to][0] + $length > MAX_INBOX || $sizes[$to][1] >= MAX_WAITING) refuse('inbox full', 507);
    if (!put(sprintf('%s/%s_%010d', $inbox, $me, $seq), $blob)) refuse('no storage', 500);
    $sizes[$to][0] += $length; $sizes[$to][1]++;
    $written[$to] = true;
}
if ($moved) {
    foreach (scandir("$base/t") as $name) {   // everybody who is asking, whether they have said where they are or not
        if ($name[0] === '.' || $name === $me) continue;
        nudge("$base/t/$name");
        unset($written[$name]);
    }
}
foreach ($written as $to => $_) nudge("$base/t/$to");
if (($head['quiet'] ?? false) === true) {
    answer(['ok' => true, 'post' => $limit]);
}

// what I have received: it goes
$mine = "$base/in/$me";
$ack = $head['ack'] ?? [];
function waitingFor($mine, $ack) {
    $waiting = [];
    if (is_dir($mine)) {
        foreach (scandir($mine) as $name) {
            if ($name[0] === '.' || substr($name, -4) === '.tmp') continue;
            $split = strrpos($name, '_');
            if ($split === false) continue;
            $from = substr($name, 0, $split);
            $seq = (int)substr($name, $split + 1);
            if (is_array($ack) && isset($ack[$from]) && is_int($ack[$from]) && $seq <= $ack[$from]) {
                @unlink("$mine/$name");
                continue;
            }
            $waiting[] = [$from, $seq, $name];
        }
    }
    usort($waiting, function ($a, $b) { return $a[1] <=> $b[1] ?: strcmp($a[0], $b[0]); });
    return $waiting;
}
$waiting = waitingFor($mine, $ack);

// nothing for me and nothing new in the room: hold the answer back until there is, or the time is up
$wait = min(max((int)($head['wait'] ?? 0), 0), MAX_WAIT);
$since = $head['since'] ?? null;
if ($wait > 0 && !$waiting && is_int($since) && $since === tick($tickFile)) {
    @set_time_limit($wait + 20);
    $until = microtime(true) + $wait;
    while (microtime(true) < $until) {
        usleep(LOOK_EVERY);
        if (connection_aborted()) exit;
        if (tick($tickFile) !== $since) break;
    }
    clearstatcache();
    @touch($base);
    $waiting = waitingFor($mine, $ack);
}

// the others' presence
$people = [];
$blobs = '';
$now = time();
foreach (scandir("$base/p") as $name) {
    if ($name[0] === '.' || $name === $me || substr($name, -4) === '.tmp') continue;
    $age = $now - (int)@filemtime("$base/p/$name");
    if ($age > PRESENCE_AGE) {
        if ($age > 120) { @unlink("$base/p/$name"); @unlink("$base/t/$name"); }
        continue;
    }
    $blob = @file_get_contents("$base/p/$name");
    if ($blob === false || $blob === '') continue;
    $people[] = [$name, strlen($blob), max($age, 0)];
    $blobs .= $blob;
}

// what is waiting for me
$room_for = min(max((int)($head['max'] ?? 1048576), 65536), MAX_ANSWER);
$messages = [];
$more = false;
$used = 0;
foreach ($waiting as [$from, $seq, $name]) {
    $size = (int)@filesize("$mine/$name");
    if ($messages && $used + $size > $room_for) { $more = true; break; }
    $blob = @file_get_contents("$mine/$name");
    if ($blob === false) continue;
    $messages[] = [$from, $seq, strlen($blob)];
    $blobs .= $blob;
    $used += strlen($blob);
}

// once in a while: rooms nobody asks about go away
if (random_int(1, 40) === 1) {
    foreach (scandir($rooms) as $name) {
        if ($name[0] === '.') continue;
        if ($now - (int)@filemtime("$rooms/$name") > ROOM_AGE) removeTree("$rooms/$name");
    }
}

answer(['ok' => true, 'p' => $people, 'in' => $messages, 'more' => $more, 'post' => $limit, 'tick' => tick($tickFile)], $blobs);
