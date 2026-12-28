from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from r2 import overlay


class Overlay(unittest.TestCase):
    def test_export_refuses_modified_inputs_and_never_replaces_target(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            out = Path(tmp) / "copy"
            source.mkdir()
            def git(*args):
                return subprocess.check_output(["git", "-C", str(source), *args]).decode().strip()
            git("init", "-q")
            file = source / overlay.FRONT
            file.parent.mkdir(parents=True)
            file.write_text("unexpected")
            git("add", ".")
            git("-c","user.name=Test","-c","user.email=test@example.invalid",
                "-c","commit.gpgSign=false","commit","-qm","fixture")
            with self.assertRaisesRegex(ValueError,"Unexpected Unsloth"):
                overlay.build(source,out)
            with patch.object(overlay,"TREE",git("rev-parse","HEAD^{tree}")):
                with self.assertRaisesRegex(ValueError,"Unreviewed"):
                    overlay.build(source,out)
                self.assertFalse(out.exists())
                out.mkdir()
                with self.assertRaisesRegex(ValueError,"new directory"):
                    overlay.build(source,out)
            self.assertEqual(file.read_text(),"unexpected")
            self.assertEqual(git("status","--porcelain"),"")

    def test_ambiguous_hook_refused(self):
        with self.assertRaises(ValueError):
            overlay.once("x x","x","y")

    def test_native_dispatch_hook(self):
        # Execute the generated admission block, with the actual TypeScript helper.
        source = overlay.adapter('''import { authFetch, getAuthSessionEpoch,
      const authEpoch = getAuthSessionEpoch();
            if (generationDecision === "pending") {
            const sourceStream =
              generationDecision === "durable"''')
        block = source[source.index("            let nyxBody"):source.index('            if (generationDecision')]
        script = """
import { compose as nyxCompose, useStudioTools as nyxStudioTools } from './nyx-turn.ts';
import assert from 'node:assert/strict';
function chat() {
  let nyxStarted = false, nyxNativeTurn = false;
  return (requestPayload, isExternalRequest=false) => {
    let generationDecision = "pending";
    const nyxPrompt = "question", currentTurnCarriesMedia = false, continuation = false;
    const options = {}, characterRun = false, resolvedThreadId = "thread";
""" + block + """
    return [generationDecision, nyxBody];
  };
}
const plain = {model:"Prometheus", max_tokens:64, enable_tools:false,
               messages:[{role:"user",content:"question"}]};
const native = chat();
const tool = {...plain, enable_tools:true, enabled_tools:["terminal","edit_file"],
              permission_mode:"ask", confirm_tool_calls:true};
const original = structuredClone(tool);
assert.deepEqual(native(tool), ["pending",undefined]);
assert.deepEqual(tool, original);
assert.deepEqual(native(plain), ["pending",undefined]);
assert.deepEqual(chat()(plain,true), ["pending",undefined]);
assert.deepEqual(chat()({...plain,model:"other"}), ["pending",undefined]);
const text = chat();
const [mode, body] = text(plain);
assert.equal(mode,"legacy");
assert.equal(JSON.parse(body).conversation,"thread");
assert.throws(()=>text(tool), /replay/);
"""
        subprocess.run(["node", "--experimental-strip-types", "--input-type=module-typescript",
                        "-e", script], cwd=overlay.HERE, check=True)
