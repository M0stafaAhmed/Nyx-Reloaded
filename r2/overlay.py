"""Build a disposable Studio checkout from the reviewed Git tree. Python 3.12+."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

TREE = "14b9250e2b42d28701151d854f2e5dfc380b800e"
FRONT = "studio/frontend/src/features/chat/api/chat-adapter.ts"
BACK = "studio/backend/main.py"
HERE = Path(__file__).resolve().parent


def checked(path, sha):
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError(f"Unreviewed Studio source: {path.name}")
    return raw.decode("utf-8")


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("Studio hook changed")
    return text.replace(old, new)


def adapter(src):
    src = once(src, 'import { authFetch, getAuthSessionEpoch,',
               'import { compose as nyxCompose, useStudioTools as nyxStudioTools, nyxReply, capture as nyxCapture } from "./nyx-turn";\nimport { attachmentBodyText as nyxFileText } from "../attachment-content";\n'
               'import { authFetch, getAuthSessionEpoch,')
    src = once(src, '      const authEpoch = getAuthSessionEpoch();',
               '''      const authEpoch = getAuthSessionEpoch();
      // Snapshot before awaits. Other Studio models retain their native path.
      let nyxPrompt: ReturnType<typeof nyxCapture> | undefined;
      try { nyxPrompt = nyxCapture(rawMessages, collectTextParts, nyxFileText); } catch { /* Reject on NYX admission. */ }
      let nyxStarted = false;
      let nyxNativeTurn = false;''')
    src = once(src, '            if (generationDecision === "pending") {',
               '''            let nyxBody: string | undefined;
            if (nyxStarted) throw new Error("NYX will not replay an admitted turn.");
            // Keep retries and tool continuations on the same native Studio path.
            if (requestPayload.model === "Prometheus" && !isExternalRequest)
              nyxNativeTurn ||= nyxStudioTools(requestPayload);
            if (requestPayload.model === "Prometheus" && !isExternalRequest && !nyxNativeTurn) {
              if (nyxPrompt === undefined || currentTurnCarriesMedia || continuation ||
                  options.side || options.pairId || characterRun || !resolvedThreadId)
                throw new Error("NYX R2 needs a new, local text turn in the main chat.");
              nyxBody = nyxCompose(requestPayload, resolvedThreadId, nyxPrompt);
              nyxStarted = true;
              generationDecision = "legacy";
            }
            if (generationDecision === "pending") {''')
    return once(src, '            const sourceStream =\n              generationDecision === "durable"',
                '''            const sourceStream = nyxBody !== undefined
              ? (nyxReply(authFetch, nyxBody, runSignal, () => authEpoch === getAuthSessionEpoch()) as AsyncGenerator<OpenAIChatChunk>)
              : generationDecision === "durable"''')


def patch(staging):
    front, back = staging / FRONT, staging / BACK
    ts = adapter(checked(front, "54dc8206c1c9e7012aa871533330e56d080d6f8e567748bb7c9a380070726ed2"))
    py = checked(back, "3ac971d42af6ab56dbdbf5ae90de0d8d51382d495e5155de814eff5de69516aa")
    anchor = 'app.include_router(auth_router, prefix = "/api/auth", tags = ["auth"])'
    py = once(py, anchor, anchor + '''

# NYX R2 isolated build. Read the local profile only during backend startup.
from r2.profile_check import check as _nyx_check
from r2.mount import install as _nyx_install
_nyx_install(app, **_nyx_check(os.environ.get("NYX_R2_PROFILE") or None))
''')
    compile(py, str(back), "exec")
    helper = front.with_name("nyx-turn.ts")
    package = back.parent / "r2"
    if helper.exists() or package.exists():
        raise ValueError("Overlay destination already in use")
    package.mkdir()
    for name in ("__init__.py", "mount.py", "studio.py", "decision.py", "turn.py", "stream.py",
                 "sources.py", "profile_check.py", "OPEN-WEBUI-LICENSE.txt", "NYX-LICENSE.txt"):
        shutil.copyfile(HERE / name, package / name)
    shutil.copyfile(HERE / helper.name, helper)
    front.write_bytes(ts.encode())
    back.write_bytes(py.encode())


def build(source, target):
    source, target = source.resolve(), target.resolve()
    if target.exists() or target.is_relative_to(source) or target.is_relative_to(HERE.parent):
        raise ValueError("Choose a new directory outside both repositories")
    def git(*args):
        return subprocess.check_output(["git", "-C", str(source), *args]).decode().strip()
    commit = git("rev-parse", "--verify", "HEAD")
    if git("rev-parse", commit + "^{tree}") != TREE:
        raise ValueError("Unexpected Unsloth tree")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "source.tar"
        stage = Path(tmp) / "build"
        stage.mkdir()
        git("archive", "--format=tar", "--output=" + str(archive), commit)
        with tarfile.open(archive) as bundle:
            bundle.extractall(stage, filter="data")
        patch(stage)
        if target.exists():
            raise FileExistsError(target)
        stage.rename(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    build(args.source, args.target)
