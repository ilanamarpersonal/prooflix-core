package io.prooflix.delta;

import io.delta.storage.HadoopFileSystemLogStore;
import java.io.BufferedWriter;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.util.Iterator;
import java.util.UUID;
import org.apache.hadoop.conf.Configuration;
import org.apache.hadoop.fs.Path;

/**
 * Delta's log store for a lake in a shared folder: create, never replace.
 *
 * <p>Two Spark applications that commit to a table at the same moment both write the same commit file
 * (00000000000000000042.json). Exactly one may succeed; the other must see that the file exists and try the next
 * version. Delta's own store for file: paths checks and then renames, so both can succeed and one commit is lost.
 * This one writes a temporary file and gives it its name with a hard link, which the file system itself refuses
 * when the name is taken, on local disks and on NFS.
 *
 * <p>Set with spark.delta.logStore.file.impl. Every application that writes to the lake must use it.
 */
public class CreateOnceFileLogStore extends HadoopFileSystemLogStore {

  public CreateOnceFileLogStore(Configuration conf) {
    super(conf);
  }

  @Override
  public void write(Path path, Iterator<String> actions, Boolean overwrite, Configuration conf) throws IOException {
    java.nio.file.Path target = Paths.get(path.toUri().getPath());
    Files.createDirectories(target.getParent());
    java.nio.file.Path tmp = target.resolveSibling("." + target.getFileName() + "." + UUID.randomUUID() + ".tmp");
    try {
      try (FileOutputStream out = new FileOutputStream(tmp.toFile());
          Writer writer = new BufferedWriter(new OutputStreamWriter(out, StandardCharsets.UTF_8))) {
        while (actions.hasNext()) {
          writer.write(actions.next());
          writer.write('\n');
        }
        writer.flush();
        out.getFD().sync(); // the commit is on the disk (or the file server) before it gets its name
      }
      if (overwrite) {
        Files.move(tmp, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
      } else {
        link(tmp, target);
      }
    } finally {
      Files.deleteIfExists(tmp);
    }
  }

  private static void link(java.nio.file.Path tmp, java.nio.file.Path target) throws IOException {
    try {
      Files.createLink(target, tmp);
    } catch (FileAlreadyExistsException e) {
      // NFS can apply the link, lose the answer and refuse its own retry: the file is ours when both are one file
      if (Files.exists(tmp) && Files.isSameFile(tmp, target)) {
        return;
      }
      throw e; // what Delta expects: it reads the winner's commit and tries the next version
    } catch (UnsupportedOperationException e) {
      throw new IOException(
          "This folder can't hold a Delta table that several Spark applications write: it has no hard links", e);
    }
  }

  @Override
  public Boolean isPartialWriteVisible(Path path, Configuration conf) {
    return false; // a file only gets its name once it is complete
  }
}
