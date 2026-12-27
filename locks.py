"""What the lock files of a project install. pc-run --connect shows it before the yes, and each build looks again at the files that it
gets. A lock file that does not say for every package what has to arrive, by a sum, is refused here and not only by its recipe.
The files come from a repository that nobody knows yet: what is not written as the package manager writes it counts as a fault."""
import json
import re
from urllib.parse import urlsplit

LOCKS = {"package-lock.json": "npm", "pnpm-lock.yaml": "pnpm", "uv.lock": "uv"}
NPM, JSR, PYPI = "registry.npmjs.org", "npm.jsr.io", "pypi.org"
# What a recipe itself fetches from, and where a place really keeps its files. A build reaches these, the hosts of its lock files and nothing else.
OF_RECIPE = {"npm": {"nodejs.org"}, "pnpm": {"nodejs.org", NPM}, "uv": {PYPI, "files.pythonhosted.org"}, "pip": {PYPI, "files.pythonhosted.org"}}
# Everybody can publish there under a name of his own.
FOR_EVERYBODY = {"codeload.github.com", "github.com", "gitlab.com", "bitbucket.org"}
# npm takes an address there for a git repository, whatever sum stands beside it, unless its path has the form of a file: these.
FILES = {"github.com": r"/[^/]+/[^/]+/(?!tree/)[^/]+/.+", "gitlab.com": r"/.+/-/.+|/.+/archive\.tar\.gz.*", "bitbucket.org": r"/[^/]+/[^/]+/get/.+",
         "gist.github.com": r"/[^/]+/[^/]+/raw/.+", "git.sr.ht": r"/[^/]+/[^/]+/archive/.+"}
SUM = re.compile(r"(?:sha(?:1|256|384|512)-[A-Za-z0-9+/]+=*(?:\s+|\Z))+")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+[0-9A-Za-z.+-]*")
# What pnpm writes about a package, and what about its place among the others. Another key, or one of these in another form, could bring in a
# package that is not counted.
OF_PACKAGE = {"resolution", "engines", "cpu", "os", "libc", "hasBin", "deprecated", "peerDependencies", "peerDependenciesMeta", "bundledDependencies", "version", "name"}
OF_SNAPSHOT = {"dependencies", "optionalDependencies", "transitivePeerDependencies", "optional", "dev"}
PACKAGE = re.compile(r"@?[^\s'@]+@[^\s']+")
# Settings of pnpm, in pnpm-workspace.yaml and below "pnpm" in package.json, that neither fetch something nor name another place to fetch from.
OF_PNPM = {"packages", "catalog", "catalogs", "catalogMode", "cleanupUnusedCatalogs", "overrides", "packageExtensions", "patchedDependencies", "allowUnusedPatches",
           "allowNonAppliedPatches", "ignorePatchFailures", "peerDependencyRules", "allowedDeprecatedVersions", "ignoredOptionalDependencies", "onlyBuiltDependencies",
           "neverBuiltDependencies", "ignoredBuiltDependencies", "allowBuilds", "strictDepBuilds", "dangerouslyAllowAllBuilds", "supportedArchitectures", "requiredScripts",
           "updateConfig", "auditConfig", "nodeLinker", "hoist", "hoistPattern", "publicHoistPattern", "shamefullyHoist", "hoistWorkspacePackages", "autoInstallPeers",
           "strictPeerDependencies", "dedupePeerDependents", "dedupeDirectDeps", "dedupeInjectedDeps", "resolvePeersFromWorkspaceRoot", "peersSuffixMaxLength", "resolutionMode",
           "linkWorkspacePackages", "preferWorkspacePackages", "injectWorkspacePackages", "syncInjectedDepsAfterScripts", "sharedWorkspaceLockfile", "saveWorkspaceProtocol",
           "savePrefix", "saveExact", "engineStrict", "verifyDepsBeforeRun", "managePackageManagerVersions", "packageManagerStrict", "packageManagerStrictVersion",
           "minimumReleaseAge", "minimumReleaseAgeExclude", "trustPolicy", "trustPolicyExclude", "trustLockfile", "blockExoticSubdeps", "includeWorkspaceRoot", "ignoreWorkspaceRootCheck"}
# The same rule as in layers/common.sh, which hands exactly these lines to pip.
PINNED = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[A-Za-z0-9._,-]+\])?[ \t]*==[ \t]*([A-Za-z0-9.!+_]+)[ \t]*(?:;[\]\[A-Za-z0-9_. '\"<>=!~(),]*)?"
                    r"(?:[ \t]+--hash=sha256:[0-9a-f]{64})+[ \t]*")


class Bad(Exception):
    """Why nothing can be installed from these files."""


class Unread(Bad):
    """This machine lacks what reads them. Its text says what brings it."""


def toml():
    """Python has it from 3.11 on; for an older one Debian and Ubuntu have a package."""
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            raise Unread("Python 3.11 reads it, or an older one with: sudo apt-get install python3-tomli") from None
    return tomllib


def yaml_reader():
    try:
        import yaml
    except ImportError:
        raise Unread("a program is missing that reads it: sudo apt-get install python3-yaml") from None
    return yaml


def lacks(recipe):
    """What this machine lacks to read the lock files of a recipe, or nothing."""
    try:
        {"uv": toml, "pnpm": yaml_reader}.get(recipe, str)()
    except Unread as reason:
        return str(reason)


def plain(name):
    """A name out of the repository in a sentence of ours: one that could look like more than a name stands in quotes."""
    return name if re.fullmatch(r"[A-Za-z0-9_.@+/-]{1,200}", name) else ascii(name[:200])


def few(faults):
    return "; ".join(faults[:3]) + (" and %d more" % (len(faults) - 3) if len(faults) > 3 else "")


def host_of(address, what, faults):
    """The host of an address, or a fault. Behind a "?" often stands a key, and only the host is shown."""
    try:
        parts = urlsplit(address)
        if parts.scheme == "https" and re.fullmatch("[a-z0-9.-]+", parts.hostname) and not parts.username:
            if re.search("[?#]", address):
                faults.append("%s comes from an address with more than a path, which may hold a key" % plain(what))
            return parts.hostname
    except (ValueError, TypeError, AttributeError):
        pass
    faults.append("%s does not come from an https address" % plain(what))
    return ""


def is_repository(address):
    parts = urlsplit(address)
    form = FILES.get(parts.hostname.removeprefix("www."))
    odd = re.search(r"[\\\s]|%2e", address, re.I) or {"", ".", ".."} & set(parts.path.split("/")[1:])
    return bool(form) and bool(odd or not re.fullmatch(form, parts.path))


def bundled(rows):
    """The packages that lie inside the archive of another one: those that it names, and what these need there. Any other one npm would
    fetch, and nothing would say what it has to be."""
    inside = set()
    for root, around in rows.items():
        named = around.get("bundleDependencies") if "node_modules" in root.split("/") else None
        left = [(root, name) for name in (needs(around) if named is True else named if isinstance(named, list) else [])]
        while left:
            path = nearest(*left.pop(), root, rows)
            if path and path not in inside and rows[path].get("inBundle") is True:
                inside.add(path)
                left += [(path, name) for name in needs(rows[path])]
    return inside


def needs(item):
    return [name for key in ("dependencies", "optionalDependencies", "peerDependencies") for name in item.get(key, {})]


def nearest(folder, name, root, rows):
    """Where the package in that folder finds another one, as Node looks for it, or nothing when that is outside of root."""
    while "%s/node_modules/%s" % (folder, name) not in rows:
        if len(folder) <= len(root):  # one that ends in node_modules/node_modules/ jumps past it
            return None
        folder = folder.rpartition("/node_modules/")[0]
    return "%s/node_modules/%s" % (folder, name)


def by_npm(data):
    """(names, places they come from) of a package-lock.json, or Bad."""
    lock = json.loads(data)
    if lock.get("lockfileVersion") not in (2, 3) or not isinstance(lock.get("packages"), dict):
        raise Bad("it is of an old form; npm 7 or later writes a new one: npm install --package-lock-only")
    names, places, faults, rows = set(), set(), [], lock["packages"]
    inside = bundled(rows)
    for path, item in rows.items():
        # The project's own folders and links to them, and what lies inside the archive of a package.
        if "node_modules" not in path.split("/") or item.get("link") is True or "resolved" not in item and path in inside:
            continue
        name = path.rpartition("node_modules/")[2]
        names.add(item.get("name") or name)
        if not SUM.fullmatch(str(item.get("integrity", ""))):
            faults.append("%s has no sum" % plain(name))
        elif item.get("hasShrinkwrap", False) is not False:  # then npm takes its dependencies from a list inside it
            faults.append("%s brings a list of packages of its own" % plain(name))
        elif not VERSION.fullmatch(str(item.get("version", ""))):  # an address there would count when "resolved" is missing
            faults.append("%s has no plain version" % plain(name))
        else:
            place = host_of(item["resolved"], name, faults) if "resolved" in item else NPM
            places.add(place)
            if place and "resolved" in item and is_repository(item["resolved"]):
                faults.append("%s comes from a git repository" % plain(name))
    if faults:
        raise Bad(few(faults))
    return names, places


def yaml_of(data):
    """The documents of a file in YAML, as the plain part of the language gives them: folders, lists and texts. What two readers could take
    in different ways is refused, for pnpm reads the file with another one."""
    yaml = yaml_reader()
    text = data.decode()
    if odd := re.search("\r(?!\n)|[^\n\r -~\u00a0-\u2027\u202a-\ufefe\uff00-\U0010ffff]", text):
        raise Bad("it has a sign that is read in different ways: %s" % ascii(odd[0]))
    documents, open_ones = [], []  # each open one: [folder or list, the key that waits for its value]
    reader = getattr(yaml, "CBaseLoader", yaml.BaseLoader)

    def put(value):
        if not open_ones:
            documents.append(value)
        elif isinstance(open_ones[-1][0], list):
            open_ones[-1][0].append(value)
        elif open_ones[-1][1] is None:
            if not isinstance(value, str) or value == "<<" or value in open_ones[-1][0]:
                raise Bad("a name in it stands there twice or is none: %s" % ascii(value)[:80])
            open_ones[-1][1] = value
        else:
            open_ones[-1][0][open_ones[-1][1]], open_ones[-1][1] = value, None

    try:
        # "?integrity: x" is the name integrity for this reader, and ?integrity for the one of pnpm, which then finds no sum.
        if any(isinstance(token, yaml.KeyToken) and text[token.start_mark.index] == "?" for token in yaml.scan(text, Loader=reader)):
            raise Bad("a name in it stands behind a question mark, which is read in different ways")
        for event in yaml.parse(text, Loader=reader):
            if getattr(event, "anchor", None) or getattr(event, "tag", None) is not None or getattr(event, "version", None) or getattr(event, "tags", None):
                raise Bad("it uses a part of YAML that no package manager writes")
            if isinstance(event, yaml.ScalarEvent):
                put(event.value)
            elif isinstance(event, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
                inner = {} if isinstance(event, yaml.MappingStartEvent) else []
                put(inner)
                open_ones.append([inner, None])
                if len(open_ones) > 20:
                    raise Bad("it is nested deeper than any package manager writes it")
            elif isinstance(event, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
                open_ones.pop()
    except yaml.YAMLError as reason:
        raise Bad("it is not YAML: %s" % ascii(" ".join(str(reason).split())[:120])) from None
    return documents


def by_pnpm(data):
    """The same of a pnpm-lock.yaml. Newer versions of pnpm write a part for themselves in front."""
    parts = yaml_of(data)
    if len(parts) not in (1, 2):
        raise Bad("it has %d parts, and pnpm writes one or two" % len(parts))
    return [part_of_pnpm(part) for part in parts][-1]


def part_of_pnpm(lock):
    if not isinstance(lock, dict) or lock.get("lockfileVersion") != "9.0":
        raise Bad("it is not of version 9.0, as pnpm 9 and later write it")
    packages, snapshots = ({} if lock.get(name, "") == "" else lock[name] for name in ("packages", "snapshots"))  # pnpm leaves empty ones out
    if not isinstance(packages, dict) or not isinstance(snapshots, dict):
        raise Bad("its packages are not listed as pnpm writes them")
    places, faults = set(), []
    for name, item in packages.items():
        if not PACKAGE.fullmatch(name) or not isinstance(item, dict) or set(item) - OF_PACKAGE:
            faults.append("%s is not listed as pnpm writes it" % plain(name))
            continue
        source = item.get("resolution")
        if not isinstance(source, dict) or set(source) - {"integrity", "tarball"} or not isinstance(source.get("integrity"), str) or not SUM.fullmatch(source["integrity"]):
            faults.append("%s has no sum" % plain(name))
        else:
            places.add(host_of(source["tarball"], name, faults) if "tarball" in source else JSR if name.startswith("@jsr/") else NPM)
    for name, item in snapshots.items():
        if not isinstance(item, dict) or set(item) - OF_SNAPSHOT:
            faults.append("%s is not listed among the snapshots as pnpm writes it" % plain(name))
        elif name.partition("(")[0] not in packages:
            faults.append("%s is among its snapshots and not among its packages" % plain(name))
    if faults:
        raise Bad(few(faults))
    return {re.sub(r"(?<=.)@.*", "", name) for name in packages}, places


def settings_of_pnpm(path, data):
    """Refuses settings that let pnpm fetch something that is not in the lock file, or from elsewhere."""
    try:
        if split(path)[1] == "package.json":
            settings = json.loads(data).get("pnpm", {})
        else:
            settings = next(iter(yaml_of(data)), "") or {}  # one with nothing but notes holds an empty text
            if len(yaml_of(data)) > 1:
                raise Bad("it has more than one part")
    except Bad as reason:
        raise type(reason)("%s: %s" % (plain(path), reason)) from None
    except (ValueError, AttributeError, RecursionError):
        raise Bad("%s cannot be read" % plain(path)) from None
    odd = [key for key in settings if key not in OF_PNPM] if isinstance(settings, dict) else ["something else than settings"]
    if odd:
        raise Bad("%s sets %s for pnpm, and with that pc-run cannot say what would be installed" % (plain(path), plain(odd[0])))


def by_uv(data):
    """The same of a uv.lock. The recipe asks only PyPI."""
    names, faults = set(), []
    for item in toml().loads(data.decode()).get("package", []):
        name, source = item["name"], item.get("source", {})
        if {"virtual", "editable"} & set(source):  # the project's own folders
            continue
        names.add(name)
        if source.get("registry", "").rstrip("/") != "https://pypi.org/simple":
            faults.append("%s does not come from pypi.org" % plain(name))
        elif not all(re.fullmatch("sha256:[0-9a-f]{64}", file.get("hash", "")) for file in [*item.get("wheels", []), *([item["sdist"]] if "sdist" in item else [])]):
            faults.append("%s has no sum" % plain(name))
    if faults:
        raise Bad(few(faults))
    return names, {PYPI} if names else set()


def by_pip(data):
    """The same of a file of requirements."""
    text = "\n".join(re.sub(r"(^|[ \t])#.*", "", line.removesuffix("\r")) for line in data.decode().split("\n"))
    lines = [re.sub("[ \t]+", " ", line) for line in re.sub(r"\\\n", " ", text).split("\n") if line.strip(" \t")]
    if faults := [line for line in lines if not PINNED.fullmatch(line)]:
        raise Bad("each line has to be NAME==VERSION with a sha256 hash, and this one is not: %s" % ascii(faults[0][:80]))
    return {PINNED.fullmatch(line)[1] for line in lines}, {PYPI}


READERS = {"npm": by_npm, "pnpm": by_pnpm, "uv": by_uv, "pip": by_pip}


def installs(recipe, name, data):
    """(names of the packages, places they come from), or Bad with the file's name."""
    try:
        return READERS[recipe](data)
    except Bad as reason:
        raise type(reason)("%s: %s" % (plain(name), reason)) from None
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Bad("%s cannot be read as a file of %s" % (plain(name), recipe)) from None


def of_entry(recipe, inputs, files):
    """{lock file: (names, places)} of what a build gets, by the entry's own words. files: {path: content}, all that the recipe will see."""
    found = [path for path in files if (path.endswith(".txt") if recipe == "pip" else LOCKS.get(split(path)[1]) == recipe)]
    if not set(found) & set(inputs):
        raise Bad("no lock file for %s is among the \"inputs\" of the entry" % recipe)
    if beside := [path for path in found if path not in inputs]:  # the recipe would install it, and nobody would notice when it changes
        raise Bad("%s is a lock file too, and only in \"reads\" of the entry. Name it in \"inputs\"" % plain(beside[0]))
    if odd := [path for path in files if recipe == "npm" and split(path)[1] == "npm-shrinkwrap.json"]:  # npm takes it instead of the lock file
        raise Bad("%s would count instead of the package-lock.json beside it" % plain(odd[0]))
    for path, data in files.items():
        if split(path)[1] in ("pnpm-workspace.yaml", "package.json") and recipe == "pnpm":
            settings_of_pnpm(path, data)
    return {path: installs(recipe, path, files[path]) for path in found}


def kind_of_file(path):
    name = split(path)[1]
    return name if name in LOCKS or name in ("package.json", "pyproject.toml", "pnpm-workspace.yaml") else "*." + name.rpartition(".")[2]


def way_out(recipe, places):
    """The hosts that a build may reach."""
    return {*places, *OF_RECIPE[recipe]} - {""}


def agreement(layer, commit, ids, files):
    """What a yes is about, for a comparison later on, and what of_entry says. layer: that part of the entry. ids: {input: its id}. files:
    {path: content}, all that the recipe will see."""
    found = of_entry(layer["recipe"], list(ids), files)
    return {"layer": layer, "commit": commit, "inputs": ids, "hosts": sorted({place for _, places in found.values() for place in places}),
            "files": sorted(set(map(kind_of_file, files)))}, found


def asks_again(agreed, now, first, main, older=False):
    """Why these packages need another yes, or nothing. agreed: what the last one was about. first: no packages were built since, and
    then it has to be exactly what was shown. After that what comes from the same places, by the same means, is covered. main: whether the
    commit is on the project's main; on another branch nobody has looked at it, so the yes is for that one commit. older: than the one
    that the packages there are from, so it would bring old versions back."""
    if not isinstance(agreed, dict) or not all(isinstance(agreed.get(key), kind) for key, kind in (("layer", dict), ("commit", str), ("inputs", dict), ("hosts", list), ("files", list))):
        return ["there is no yes for them yet"]
    if agreed["layer"] != now["layer"]:
        return ["the \"layer\" of the entry changed since the last yes"]
    more = lambda key: [plain(str(item)) for item in now[key] if item not in agreed[key]]
    other = now["commit"] != agreed["commit"]
    return [words % ", ".join(found) for words, found in (
        ("commit %s is not on main, and the last yes was for another one", [now["commit"][:9]] if not main and other else []),
        ("commit %s is older than the one that the packages there are from, or this clone does not know that one", [now["commit"][:9]] if main and older and other else []),
        ("%s changed since the yes, and nothing was built from what it was about", [plain(path) for path in now["inputs"] if first and now["inputs"][path] != agreed["inputs"].get(path)]),
        ("packages would come from another place: %s", more("hosts")), ("files of another kind would go into the build: %s", more("files"))) if found]


def split(path):
    folder, _, name = path.rpartition("/")
    return folder, name
