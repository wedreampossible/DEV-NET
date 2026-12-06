/* Read-only router helper. plan emits NUL-delimited relative path pairs only. */
import * as fs from "fs";
import * as digest from "digest";

let mode = ARGV[0], source = ARGV[1], target = ARGV[2];
if (index(["inspect", "stamp", "plan", "verify"], mode) < 0 ||
    length(ARGV) != ((mode == "plan" || mode == "verify") ? 3 : 2))
    die("Expected inspect/stamp SOURCE or plan/verify SOURCE TARGET");

function deviceId(s) { return sprintf("%d:%d", s.dev.major, s.dev.minor); }
function inodeId(s) { return sprintf("%s:%d", deviceId(s), s.inode); }

function rootCheck(path) {
    if (type(path) != "string" || fs.realpath(path) != path ||
        (path != "/overlay" && index(path, "/tmp/") != 0) ||
        fs.lstat(path)?.type != "directory")
        die("Unexpected audit root");
}
rootCheck(source);
if (target) {
    rootCheck(target);
    if (target == "/overlay" || target == source ||
        index(target + "/", source + "/") == 0 || index(source + "/", target + "/") == 0)
        die("Source and destination must be independent directories");
}

/* ucode's lstat exposes the containing device but omits st_rdev. Parse only
   the numeric ls prefix; a filename (including quotes/newlines) is data. */
function specialDevice(path) {
    let quoted = "'" + replace(path, /'/g, "'\\''") + "'";
    let h = fs.popen("LC_ALL=C ls -ldn " + quoted, "r");
    if (!h) die("Cannot inspect special device");
    let line = h.read("all");
    let status = h.close();
    let m = match(line, /^[cb][^ ]*[[:space:]]+[0-9]+[[:space:]]+[0-9]+[[:space:]]+[0-9]+[[:space:]]+([0-9]+),[[:space:]]*([0-9]+)[[:space:]]/);
    if (status != 0 || !m) die("Cannot identify special device");
    return m[1] + ":" + m[2];
}

function scan(root, isSource) {
    let backing = deviceId(fs.lstat(root));
    let tree = { paths: {}, groups: {}, stamp: [] };

    function walk(rel) {
        let path = rel ? root + "/" + rel : root;
        let s = fs.lstat(path);
        if (!s || deviceId(s) != backing) die("Unreadable entry or nested filesystem");
        let special = (s.type == "char" || s.type == "block") ? specialDevice(path) : null;
        if (rel == "lost+found") {
            let entries = (s.type == "directory") ? fs.lsdir(path) : null;
            if (isSource || entries == null || length(entries)) die("Unexpected lost+found");
            return;
        }
        if (s.type == "directory") {
            let entries = fs.lsdir(path);
            if (entries == null) die("Cannot list directory");
            if (rel == "work") {
                if (length(entries) && (!isSource || length(entries) != 1 || entries[0] != "work"))
                    die("Unexpected overlay work area");
                if (length(entries)) {
                    let child = fs.lstat(path + "/work");
                    let contents = child?.type == "directory" ? fs.lsdir(path + "/work") : null;
                    if (!child || deviceId(child) != backing || contents == null || length(contents))
                        die("Overlay scratch directory is active");
                }
            } else {
                for (let name in sort(entries)) walk(rel ? rel + "/" + name : name);
            }
        } else {
            let id = inodeId(s);
            if (!tree.groups[id]) tree.groups[id] = [];
            push(tree.groups[id], rel);
            if ((s.nlink > 1 && s.type != "file" && !(s.type == "char" && special == "0:0")) ||
                (rel == "upper/etc/config/fstab" && (s.type != "file" || s.nlink != 1)))
                die("Unsupported hard-link group or fstab");
        }
        if (mode == "stamp") {
            let data = null;
            if (s.type == "file") {
                data = digest.sha256_file(path);
                if (type(data) != "string" || length(data) != 64) die("Cannot hash regular file");
            } else if (s.type == "link") {
                data = fs.readlink(path);
                if (type(data) != "string") die("Cannot inspect symlink");
            }
            push(tree.stamp, [rel, s.type, deviceId(s), s.inode, s.uid, s.gid,
                              s.mode, s.nlink, s.size, s.mtime, s.ctime, special, data]);
        }
        tree.paths[rel] = {
            id: inodeId(s), type: s.type, links: s.nlink, device: special,
            uid: s.uid, gid: s.gid, mode: s.mode, mtime: s.mtime
        };
    }

    walk("");
    for (let id, paths in tree.groups) {
        if (length(paths) != tree.paths[paths[0]].links) die("Hard-link group extends outside the scanned tree");
    }
    return tree;
}

let src = scan(source, true);
if (mode == "stamp") {
    printf("%s\n", digest.sha256(sprintf("%J", src.stamp)));
} else if (mode == "inspect") {
    let aliases = 0, groups = 0;
    for (let id, paths in src.groups) {
        if (length(paths) > 1 && src.paths[paths[0]].type == "char") {
            aliases += length(paths);
            groups++;
        }
    }
    printf("Linked 0:0 whiteout groups=%d paths=%d\n", groups, aliases);
} else {
    let dst = scan(target, false), owner = {}, pairs = [];
    if (length(keys(src.paths)) != length(keys(dst.paths))) die("Tree membership differs");
    for (let path, a in src.paths) {
        let b = dst.paths[path];
        if (!b || a.type != b.type || a.device != b.device) die("Object or device identity differs");
        if (a.type == "directory") continue;
        if (owner[b.id] && owner[b.id] != a.id) die("Unrelated objects share a destination inode");
        owner[b.id] = a.id;
    }
    for (let id, paths in src.groups) {
        let first = paths[0], origin = src.paths[first];
        let expected = null;
        if (mode == "plan" && length(paths) > 1 && origin.type == "file") {
            expected = digest.sha256_file(source + "/" + first);
            if (type(expected) != "string" || length(expected) != 64)
                die("Cannot authenticate regular-file link group");
        }
        for (let member in paths) {
            let copy = dst.paths[member];
            if (length(paths) > 1 && (copy.uid != origin.uid || copy.gid != origin.gid ||
                copy.mode != origin.mode || copy.mtime != origin.mtime))
                die("Hard-link member metadata differs");
            if (expected != null && digest.sha256_file(target + "/" + member) != expected)
                die("Regular-file link group content differs");
            if (copy.id == dst.paths[first].id) continue;
            if (mode != "plan" || !(origin.type == "file" || (origin.type == "char" && origin.device == "0:0")))
                die("Hard-link topology differs");
            push(pairs, first, member);
        }
    }
    /* Nothing is emitted until every path and group has been checked. */
    for (let name in pairs) printf("%s%c", name, 0);
}
