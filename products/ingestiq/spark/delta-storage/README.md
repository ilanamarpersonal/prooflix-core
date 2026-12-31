# prooflix-delta-storage

Delta's log store for a lake in a shared folder (`CreateOnceFileLogStore`): the commit file is created with a hard link, so
two Spark applications can't both create the same one. Why: `docs/distributed-compute-design.md`, section 4.2.

`products/ingestiq/Dockerfile` builds it into the `prooflix-spark` image (JDK 17, against the image's own Delta and Hadoop jars):

```bash
products/ingestiq/spark/delta-storage/build.sh <folder with Spark's jars> <folder with Delta's jars> prooflix-delta-storage.jar
```

`prooflix storage-check <folder>` races several writers on a real folder (`StorageCheck`); `tests/test_delta_storage.py` runs both.
