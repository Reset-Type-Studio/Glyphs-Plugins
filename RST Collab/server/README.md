# RST Collab server (relay)

`relay.php` lets the people of one RST Collab session reach each other when they are not on
the same local network (mode **Server** in the palette). It is a mailbox: per session it keeps
the last presence of each person and the messages waiting for each person, and hands them out
when asked. Everything it keeps is encrypted by the plugins with keys made from the session
code, which never reaches the server.

There is no server of ours. Whoever wants sessions across networks puts the file on a website
of their own, once per team.

## Where the file is

Inside the plugin: `RSTCollab.glyphsPalette/Contents/Resources/relay.php`. That copy has no key
and refuses everybody. The one to upload is saved from Glyphs, with a key in it:

**RST Collab palette > Server > Set up a server…** (later: click your colour dot > **Server…**)

1. **Save relay.php…** writes the file with a key made on that Mac (the file holds only the
   key's SHA-256).
2. Upload it to any folder of a site with PHP 7.1 or newer. No database, nothing to configure.
3. Paste its address and press **Test**. The window says what is wrong in plain words (no file
   there, no PHP, an older file, nowhere to write, another key) or keeps the server.

Nobody else sets anything up. The host's **Copy invitation** gives one line of text,
`https://site/folder/relay.php#<server key>-<session code>`, and the guests paste it in the
palette. Whoever joins through an invitation keeps that server and can host on it afterwards.

## Updating it

The plugin knows which file it needs (`RELAY_REV` in `collab_relay.py`, `REV` in `relay.php`).
When the file on a site is older, the palette says "The server file is out of date" and the
server window says the same after Test. Then: **Save relay.php…** again and upload it **over
the old file**. The saved file has the same key as before, so the address and everybody's
saved server go on working; nobody else does anything. Sessions that are open while the file
is replaced go on: the rooms are on disk, not in the file.

A relay newer than a plugin says so too ("This RST Collab is older than the server"): that
person updates the plugin.

## Who may use it

Whoever brings the server's key, which travels inside the invitations. It keeps strangers who
find the address from using the server as a mailbox; it is not what protects a session (that
is the session code, which never reaches the server). To change the key: delete the
preferences `com.resettype.Collab.server` and `…serverkey`, save a new file, upload it, Test;
everybody then needs a new invitation.

## What it costs the host

Each person in a session keeps one request open that the server answers when something happens
(held up to ten seconds): one sleeping PHP process per person, all the time, plus a short
request whenever they have something to say (about five a second while a cursor moves). Shared
hostings allow a limited number of processes at once, often 20 to 40, and going over that
takes the whole website down. So the file takes at most `MAX_ONLINE` people at the same time
(20, at the top of the file; it answers "full" to the rest). A font goes through once per
guest who joins. Rooms nobody asks about are removed after 15 minutes.

Data goes to `rstcollab-data-<16 hex>`: next to the website's root folder when the hosting
allows it, else next to the file (closed with `.htaccess`), else the temporary folder.
