package io.prooflix.delta;

import io.delta.storage.LogStore;
import java.io.IOException;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.List;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import org.apache.hadoop.conf.Configuration;

/**
 * One of several writers that race to create the same commit files (prooflix storage-check starts them).
 *
 * <p>Arguments: folder, this writer's number, how many writers, how many files, the log store's class. The writers
 * meet before every file, so they really write it at the same moment. Each prints the files it won: a file with two
 * winners is a commit that would be lost. It also stops when this machine sees the others' new files late: a Spark
 * application that takes over from one on another machine would then miss its last commits.
 */
public final class StorageCheck {
  private static final long WAIT_MS = 120_000; // for the others to start
  private static final long LATE_MS = 5_000; // after that they are at the same file, so a wait is the folder's

  public static void main(String[] args) throws Exception {
    Path folder = Paths.get(args[0]);
    int me = Integer.parseInt(args[1]);
    int writers = Integer.parseInt(args[2]);
    int files = Integer.parseInt(args[3]);
    Configuration conf = new Configuration();
    LogStore store = (LogStore) Class.forName(args[4]).getConstructor(Configuration.class).newInstance(conf);
    Path meet = Files.createDirectories(folder.resolve("meet"));
    Path log = Files.createDirectories(folder.resolve("_delta_log"));
    for (int n = 0; n < files; n++) {
      Files.createFile(meet.resolve(n + "." + me));
      await(meet, n, writers);
      Path file = log.resolve(String.format("%020d.json", n));
      try {
        store.write(new org.apache.hadoop.fs.Path(file.toUri()), List.of("writer " + me).iterator(), false, conf);
        System.out.println("won " + n);
      } catch (FileAlreadyExistsException | org.apache.hadoop.fs.FileAlreadyExistsException e) {
        // another writer was first, as it should be
      }
    }
    System.out.println("done");
  }

  private static void await(Path meet, int n, int writers) throws IOException, InterruptedException {
    long end = System.currentTimeMillis() + (n == 0 ? WAIT_MS : LATE_MS);
    for (int w = 0; w < writers; w++) {
      while (!Files.exists(meet.resolve(n + "." + w))) {
        if (System.currentTimeMillis() > end && n > 0) {
          throw new IOException("LATE: this machine didn't see a file of writer " + w + " after " + LATE_MS / 1000
              + " seconds");
        }
        if (System.currentTimeMillis() > end) {
          try (Stream<Path> seen = Files.list(meet)) {
            throw new IOException("Writer " + w + " didn't come to file " + n + "; seen: "
                + seen.map(p -> p.getFileName().toString()).filter(s -> s.startsWith(n + ".")).collect(Collectors.toList()));
          }
        }
        Thread.onSpinWait();
      }
    }
  }
}
