"""Generate `display/gpu/src/layout_check.rs` from the pinned Khronos `vk.xml` (build E's Task 8;
the spike's `tools/spike_vulkan/timing/tools/gen_layout_check.py`, carried over).

`display/gpu/src/ffi.rs` writes by hand what `ash` 0.38 (Vulkan headers 1.3.281) lacks:
`VK_EXT_present_timing` (spec revision 3) and `VK_KHR_present_id2`. For every struct, constant,
command and extension name this file lists, the generated file holds compile-time assertions whose
expected values come from `vk.xml` alone: each struct's size, alignment, and every member's offset
and Rust type (the C layout of a 64-bit Linux target); each enum or bit value; each command's full
signature and its name; each extension's name. A mismatch fails `cargo build`.

The other direction -- **nothing in `ffi.rs` that this file does not check** -- is held by
`rust_items`, this file's own reading of `ffi.rs`: a tokenizer for the Rust it is written in
(comments, strings, byte and C strings, raw strings, characters and lifetimes), then the items at the
top level of the file. `main` refuses to write a check while `ffi.rs` declares a `#[repr(C)]`
struct, a constant or a command type it does not list, and `tests/test_display_ffi.py` holds it to
that with the same function.

usage: python3 display/tools/gen_layout_check.py <vk.xml> <ffi.rs> <out.rs>
       python3 display/tools/gen_layout_check.py --check <vk.xml> <ffi.rs> <out.rs>
         (writes nothing; exits 1 unless <out.rs> is exactly what would be written)
"""

from __future__ import annotations

import hashlib
import re
import sys
import xml.etree.ElementTree as ET

STRUCTS = [
    "VkPhysicalDevicePresentTimingFeaturesEXT", "VkPresentTimingSurfaceCapabilitiesEXT",
    "VkSwapchainCalibratedTimestampInfoEXT", "VkSwapchainTimingPropertiesEXT",
    "VkSwapchainTimeDomainPropertiesEXT", "VkPastPresentationTimingInfoEXT",
    "VkPastPresentationTimingPropertiesEXT", "VkPastPresentationTimingEXT",
    "VkPresentTimingsInfoEXT", "VkPresentTimingInfoEXT", "VkPresentStageTimeEXT",
    "VkPhysicalDevicePresentId2FeaturesKHR", "VkSurfaceCapabilitiesPresentId2KHR", "VkPresentId2KHR",
]
CONSTANTS = [  # the Rust name; the vk.xml name is "VK_" + this
    "TIME_DOMAIN_PRESENT_STAGE_LOCAL_EXT", "TIME_DOMAIN_SWAPCHAIN_LOCAL_EXT",
    "ERROR_PRESENT_TIMING_QUEUE_FULL_EXT", "SWAPCHAIN_CREATE_PRESENT_TIMING_BIT_EXT",
    "SWAPCHAIN_CREATE_PRESENT_ID_2_BIT_KHR", "PRESENT_STAGE_QUEUE_OPERATIONS_END_BIT_EXT",
    "PRESENT_STAGE_REQUEST_DEQUEUED_BIT_EXT", "PRESENT_STAGE_IMAGE_FIRST_PIXEL_OUT_BIT_EXT",
    "PRESENT_STAGE_IMAGE_FIRST_PIXEL_VISIBLE_BIT_EXT",
]
COMMANDS = ["vkSetSwapchainPresentTimingQueueSizeEXT", "vkGetSwapchainTimingPropertiesEXT",
            "vkGetSwapchainTimeDomainPropertiesEXT", "vkGetPastPresentationTimingEXT"]
EXTENSIONS = {"EXT_PRESENT_TIMING_NAME": "VK_EXT_present_timing", "KHR_PRESENT_ID2_NAME": "VK_KHR_present_id2"}
#: The one constant of `ffi.rs` that is not a Vulkan value: the commands' names, each checked
#: against `COMMANDS` by its index.
COMMAND_NAMES = "COMMAND_NAMES"

RUST = {"uint32_t": "u32", "uint64_t": "u64", "int32_t": "i32", "void": "c_void",
        "VkBool32": "vk::Bool32", "VkStructureType": "vk::StructureType", "VkResult": "vk::Result",
        "VkTimeDomainKHR": "vk::TimeDomainKHR", "VkDevice": "vk::Device", "VkSwapchainKHR": "vk::SwapchainKHR"}
SCALAR = {"uint32_t": 4, "int32_t": 4, "uint64_t": 8}


def snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def stype_constant(value: str) -> str:
    """The Rust constant `ffi.rs` gives an sType value: `ST_` and the rest of its vk.xml name."""
    return "ST_" + value[len("VK_STRUCTURE_TYPE_"):]


def pfn(command: str) -> str:
    """The Rust type `ffi.rs` gives a command's pointer: `Pfn` and its name without `vk`."""
    return "Pfn" + command[2:]


# ---------------------------------------------------------------------------------------------
# Reading ffi.rs: a tokenizer for its Rust, then the items at the top level of the file
# ---------------------------------------------------------------------------------------------

class RustSyntax(ValueError):
    """`ffi.rs` holds something this reading does not know how to read: said, never guessed."""


def _tokens(source: str):
    """**The tokens of `source`**, comments dropped: `(kind, text)` with kind one of `ident`,
    `punct`, `string` (its text the literal's contents: a plain, byte, C or raw string), `char`,
    `lifetime` and `number`."""
    i, n = 0, len(source)
    while i < n:
        c = source[i]
        if c.isspace():
            i += 1
        elif source.startswith("//", i):
            end = source.find("\n", i)
            i = n if end < 0 else end + 1
        elif source.startswith("/*", i):
            depth, i = 1, i + 2
            while depth:
                if i >= n:
                    raise RustSyntax("a block comment is never closed")
                if source.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                elif source.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
        elif c in "bcr" and _raw_or_prefixed(source, i) is not None:
            text, i = _raw_or_prefixed(source, i)
            yield "string", text
        elif c == '"':
            text, i = _quoted(source, i)
            yield "string", text
        elif c == "'":
            # A character ('a', '\n', '\u{..}') or a lifetime ('a with no closing quote).
            if i + 2 < n and source[i + 1] != "\\" and source[i + 2] == "'":
                yield "char", source[i + 1]
                i += 3
            elif source[i + 1] == "\\":
                end = source.find("'", i + 2)
                if end < 0:
                    raise RustSyntax("a character literal is never closed")
                yield "char", source[i + 1:end]
                i = end + 1
            else:
                j = i + 1
                while j < n and (source[j].isalnum() or source[j] == "_"):
                    j += 1
                yield "lifetime", source[i:j]
                i = j
        elif c.isalpha() or c == "_":
            j = i
            while j < n and (source[j].isalnum() or source[j] == "_"):
                j += 1
            yield "ident", source[i:j]
            i = j
        elif c.isdigit():
            j = i
            while j < n and (source[j].isalnum() or source[j] == "_"):
                j += 1
            yield "number", source[i:j]
            i = j
        else:
            for p in ("::", "->", "=>", "<<", ">>", "=="):
                if source.startswith(p, i):
                    yield "punct", p
                    i += len(p)
                    break
            else:
                yield "punct", c
                i += 1


def _quoted(source: str, i: int) -> tuple[str, int]:
    """The string starting at the quote at `i`: its contents (escapes kept as written), and the
    position after its closing quote."""
    j = i + 1
    while j < len(source):
        if source[j] == "\\":
            j += 2
        elif source[j] == '"':
            return source[i + 1:j], j + 1
        else:
            j += 1
    raise RustSyntax("a string is never closed")


def _raw_or_prefixed(source: str, i: int):
    """A `b"…"`, `c"…"`, `r"…"`, `r#"…"#` (and `br`, `cr`) literal at `i`, or None where the
    letter starts an identifier."""
    j = i
    while j < len(source) and source[j] in "bcr" and j - i < 2:
        j += 1
    prefix = source[i:j]
    if prefix not in ("b", "c", "r", "br", "cr"):
        # Only as far as a valid prefix: "bc" and the like are identifiers.
        for k in range(len(prefix), 0, -1):
            if prefix[:k] in ("b", "c", "r", "br", "cr"):
                prefix, j = prefix[:k], i + k
                break
        else:
            return None
    if "r" in prefix:
        hashes = 0
        while j < len(source) and source[j] == "#":
            hashes, j = hashes + 1, j + 1
        if j >= len(source) or source[j] != '"':
            return None
        close = '"' + "#" * hashes
        end = source.find(close, j + 1)
        if end < 0:
            raise RustSyntax("a raw string is never closed")
        return source[j + 1:end], end + len(close)
    if j < len(source) and source[j] == '"':
        return _quoted(source, j)
    return None


def rust_items(source: str) -> dict:
    """**What `ffi.rs` declares at its top level**, by its own tokens: `structs` (each `#[repr(C)]`
    struct, the only kind of struct whose layout matters to Vulkan), `other_structs`, `consts`,
    `types` (`type` aliases: the commands' pointers), `fns`, and `command_names` (the strings of the
    `COMMAND_NAMES` array, in order). Anything else at the top level (`use`, `impl`) is passed over
    whole, by its braces."""
    tokens = list(_tokens(source))
    items = {"structs": [], "other_structs": [], "consts": [], "types": [], "fns": [], "command_names": []}
    i, n = 0, len(tokens)

    def skip_group(i: int) -> int:
        """Past the bracketed group whose opening token is at `i`."""
        pairs = {"(": ")", "[": "]", "{": "}"}
        stack = [pairs[tokens[i][1]]]
        i += 1
        while stack:
            if i >= n:
                raise RustSyntax("a bracket is never closed")
            kind, text = tokens[i]
            if kind == "punct" and text in pairs:
                stack.append(pairs[text])
            elif kind == "punct" and text in ")]}":
                if text != stack.pop():
                    raise RustSyntax(f"a {text} closes another bracket")
            i += 1
        return i

    def to_end(i: int) -> int:
        """Past the item that starts at `i`: its `;` at depth 0, or its body's braces."""
        while i < n:
            kind, text = tokens[i]
            if kind == "punct" and text == ";":
                return i + 1
            if kind == "punct" and text == "{":
                # A body (`struct`, `impl`, `fn`), or a `use` list, whose `;` follows it.
                i = skip_group(i)
                return i + 1 if i < n and tokens[i] == ("punct", ";") else i
            if kind == "punct" and text in "([":
                i = skip_group(i)
                continue
            i += 1
        raise RustSyntax("an item is never ended")

    while i < n:
        repr_c = False
        while tokens[i] == ("punct", "#"):
            j = i + 1
            if tokens[j] == ("punct", "!"):
                j += 1
            if tokens[j] != ("punct", "["):
                raise RustSyntax("a # that starts no attribute")
            end = skip_group(j)
            inner = [t for t in tokens[j + 1:end - 1]]
            if inner[:1] == [("ident", "repr")] and ("ident", "C") in inner:
                repr_c = True
            i = end
        if i >= n:
            break
        if tokens[i] == ("ident", "pub"):
            i += 1
            if tokens[i] == ("punct", "("):
                i = skip_group(i)
        # `unsafe fn`, `extern "C" fn`, `const fn`: the qualifiers before the item's own keyword.
        while True:
            if tokens[i] in (("ident", "unsafe"), ("ident", "async")):
                i += 1
            elif tokens[i] == ("ident", "extern"):
                i += 2 if tokens[i + 1][0] == "string" else 1
            elif tokens[i] == ("ident", "const") and tokens[i + 1] in (("ident", "fn"), ("ident", "unsafe")):
                i += 1
            else:
                break
        kind, word = tokens[i]
        if kind != "ident":
            raise RustSyntax(f"an item starts with {word!r}")
        if word in ("struct", "const", "type", "fn", "static"):
            name = tokens[i + 1][1]
            if word == "struct":
                items["structs" if repr_c else "other_structs"].append(name)
            elif word in ("const", "static"):
                items["consts"].append(name)
                if name == COMMAND_NAMES:
                    end = to_end(i)
                    items["command_names"] = [text for k, text in tokens[i:end] if k == "string"]
                    i = end
                    continue
            elif word == "type":
                items["types"].append(name)
            else:
                items["fns"].append(name)
        elif word not in ("use", "impl", "mod", "enum", "trait", "macro_rules"):
            raise RustSyntax(f"an item this reading does not know: {word!r}")
        i = to_end(i)
    return items


def unchecked(items: dict, stypes: list[str]) -> list[str]:
    """**What `ffi.rs` declares that the generated file does not check**, one sentence each: a
    `#[repr(C)]` struct not in `STRUCTS`, a constant that is neither in `CONSTANTS`, an sType of a
    listed struct, an extension's name nor `COMMAND_NAMES`, a type alias that is not a listed
    command's pointer, and `COMMAND_NAMES` other than `COMMANDS` in order."""
    out = []
    structs = {s[2:] for s in STRUCTS}
    for name in items["structs"]:
        if name not in structs:
            out.append(f"the #[repr(C)] struct {name} is in no list of the generator's")
    consts = set(CONSTANTS) | {stype_constant(v) for v in stypes} | set(EXTENSIONS) | {COMMAND_NAMES}
    for name in items["consts"]:
        if name not in consts:
            out.append(f"the constant {name} is in no list of the generator's")
    commands = {pfn(c) for c in COMMANDS}
    for name in items["types"]:
        if name not in commands:
            out.append(f"the type {name} is no listed command's pointer")
    if items["command_names"] != COMMANDS:
        out.append(f"COMMAND_NAMES is {items['command_names']}, and the generator lists {COMMANDS}")
    return out


# ---------------------------------------------------------------------------------------------
# The check, from vk.xml
# ---------------------------------------------------------------------------------------------

def generate(raw: bytes) -> tuple[str, list[str]]:
    """The generated file's text from `vk.xml`'s bytes, and the sType values of the listed
    structs (their constants are `ffi.rs`'s `ST_…`)."""
    root = ET.fromstring(raw)
    types = {t.get("name") or t.findtext("name"): t for t in root.find("types").findall("type")}
    exts = {e.get("name"): e for e in root.iter("extension")}
    header = re.search(r"VK_HEADER_VERSION</name> (\d+)", raw.decode()).group(1)

    def kind(name):
        t = types.get(name)
        return None if t is None else t.get("category")

    def size_align(base, ptr):
        if ptr or base in ("VkDevice",):
            return 8, 8
        if base in SCALAR:
            return SCALAR[base], SCALAR[base]
        k = kind(base)
        if k in ("enum", "bitmask") or base in ("VkBool32", "VkFlags"):
            return 4, 4
        if k == "handle":  # non-dispatchable handles are 64-bit on every 64-bit platform
            return 8, 8
        raise SystemExit(f"no size rule for {base}")

    def rust_type(base, ptr, const):
        if base in RUST:
            r = RUST[base]
        elif kind(base) == "bitmask":
            r = "u32"  # ffi.rs uses plain u32 for VkFlags typedefs
        elif base in STRUCTS:
            r = base[2:]
        else:
            raise SystemExit(f"no Rust type for {base}")
        return f"*{'const' if const else 'mut'} {r}" if ptr else r

    def member(m):
        text = "".join(m.itertext())
        base = m.find("type").text
        ptr = text.count("*")
        assert ptr <= 1, text
        return m.find("name").text, base, ptr == 1, text.strip().startswith("const")

    out = [f"// Generated by display/tools/gen_layout_check.py from Khronos vk.xml (VK_HEADER_VERSION {header},",
           f"// sha256 {hashlib.sha256(raw).hexdigest()}). Do not edit: a mismatch with ffi.rs fails the build.",
           "#![allow(dead_code)]", "use crate::ffi::*;", "use ash::vk;", "use core::ffi::c_void;",
           "use core::mem::{align_of, offset_of, size_of};", "",
           "const fn same(a: &[u8], b: &[u8]) -> bool {",
           "    if a.len() != b.len() { return false; }",
           "    let mut i = 0;",
           "    while i < a.len() { if a[i] != b[i] { return false; } i += 1; }",
           "    true", "}", ""]
    stypes = {}
    for s in STRUCTS:
        rs, offset, align = s[2:], 0, 1
        checks, typechecks = [], []
        for m in types[s].findall("member"):
            name, base, ptr, const = member(m)
            sz, al = size_align(base, ptr)
            offset = (offset + al - 1) // al * al
            align = max(align, al)
            f = snake(name)
            checks.append(f"const _: () = assert!(offset_of!({rs}, {f}) == {offset});")
            typechecks.append(f"    let _: &{rust_type(base, ptr, const)} = &s.{f};")
            if name == "sType":
                stypes[m.get("values")] = s
            offset += sz
        size = (offset + align - 1) // align * align
        out.append(f"// {s}")
        out.append(f"const _: () = assert!(size_of::<{rs}>() == {size} && align_of::<{rs}>() == {align});")
        out += checks
        out.append(f"#[allow(non_snake_case)]\nfn _types_{rs}(s: &{rs}) {{")
        out += typechecks
        out += ["}", ""]

    def value(name):
        for e in root.iter("enum"):
            if e.get("name") != name:
                continue
            if e.get("alias"):
                return value(e.get("alias"))
            if e.get("value") is not None:
                v = e.get("value")
                return int(v, 16) if v.startswith("0x") else int(v)
            if e.get("bitpos") is not None:
                return 1 << int(e.get("bitpos"))
            if e.get("offset") is not None:
                number = e.get("extnumber")
                if number is None:
                    owner = next(x for x in exts.values() if e in list(x.iter("enum")))
                    number = owner.get("number")
                v = 1000000000 + (int(number) - 1) * 1000 + int(e.get("offset"))
                return -v if e.get("dir") == "-" else v
        raise SystemExit(f"{name} not in vk.xml")

    out.append("// sType values (1000000000 + (extension number - 1) * 1000 + offset)")
    for st in stypes:
        out.append(f"const _: () = assert!({stype_constant(st)} == {value(st)});")
    out.append("// Enum and bit values")
    for c in CONSTANTS:
        out.append(f"const _: () = assert!({c} == {value('VK_' + c)});")
    out.append("// Command signatures")
    for c in COMMANDS:
        cmd = next(x for x in root.iter("command") if x.findtext("proto/name") == c)
        params = [rust_type(*member(p)[1:]) for p in cmd.findall("param")]
        ret = RUST[cmd.find("proto/type").text]
        out.append(f"const _: Option<unsafe extern \"system\" fn({', '.join(params)}) -> {ret}> = None::<{pfn(c)}>;")
        out.append(f"const _: () = assert!(same({COMMAND_NAMES}[{COMMANDS.index(c)}].to_bytes(), b\"{c}\"));")
    out.append("// Extension names")
    for rs, name in EXTENSIONS.items():
        assert name in exts, name
        out.append(f"const _: () = assert!(same({rs}.to_bytes(), b\"{name}\"));")
    return "\n".join(out) + "\n", list(stypes)


def main(argv: list[str]) -> int:
    check = argv[:1] == ["--check"]
    if check:
        argv = argv[1:]
    if len(argv) != 3:
        print("usage: gen_layout_check.py [--check] <vk.xml> <ffi.rs> <out.rs>", file=sys.stderr)
        return 2
    xml_path, ffi_path, out_path = argv
    text, stypes = generate(open(xml_path, "rb").read())
    missing = unchecked(rust_items(open(ffi_path, encoding="utf-8").read()), stypes)
    if missing:
        for sentence in missing:
            print(f"gen_layout_check: {sentence}", file=sys.stderr)
        return 1
    if check:
        try:
            same = open(out_path, encoding="utf-8").read() == text
        except FileNotFoundError:
            same = False
        if not same:
            print(f"gen_layout_check: {out_path} is not what {xml_path} gives", file=sys.stderr)
        return 0 if same else 1
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"wrote {out_path}: {len(STRUCTS)} structs, {len(stypes)} sTypes, {len(CONSTANTS)} constants, "
          f"{len(COMMANDS)} commands, {len(EXTENSIONS)} names")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
