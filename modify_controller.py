import sys

with open('src/controller/proxy/controller.go', 'r') as f:
    lines = f.readlines()

# Add imports
import_block_end = -1
for i, line in enumerate(lines):
    if line.strip() == ')':
        if i < 50: # Assume imports are near the top
            import_block_end = i
            break

if import_block_end != -1:
    lines.insert(import_block_end, '\t"github.com/goharbor/harbor/src/controller/event/metadata"\n')
    lines.insert(import_block_end, '\t"github.com/goharbor/harbor/src/pkg/notifier/event"\n')
    lines.insert(import_block_end, '\t"github.com/goharbor/harbor/src/lib/q"\n')

# Replace EnsureTag function
start_line = -1
for i, line in enumerate(lines):
    if 'func (c *controller) EnsureTag' in line:
        start_line = i
        break

if start_line == -1:
    print("EnsureTag function not found")
    sys.exit(1)

end_line = -1
brace_count = 0
started = False
for i in range(start_line, len(lines)):
    line = lines[i]
    brace_count += line.count('{')
    brace_count -= line.count('}')
    if brace_count > 0:
        started = True
    if started and brace_count == 0:
        end_line = i
        break

if end_line == -1:
    print("End of EnsureTag function not found")
    sys.exit(1)

new_func = """func (c *controller) EnsureTag(ctx context.Context, art lib.ArtifactInfo, tagName string) error {
	// search the digest in cache and query with trimmed digest
	var trimmedDigest string
	err := c.cache.Fetch(ctx, TrimmedManifestlist+art.Digest, &trimmedDigest)
	if errors.Is(err, cache.ErrNotFound) { // nolint:revive
		// skip to update digest, continue
	} else if err != nil {
		// for other error, return
		return err
	} else {
		// found in redis, update the digest
		art.Digest = trimmedDigest
		log.Debugf("Found trimmed digest: %v", trimmedDigest)
	}
	a, err := c.local.GetManifest(ctx, art)
	if err != nil {
		return err
	}
	if a == nil {
		return fmt.Errorf("the artifact is not ready yet, failed to tag it to %v", tagName)
	}

	q := &q.Query{
		Keywords: map[string]interface{}{
			"repository_id": a.RepositoryID,
			"artifact_id":   a.ID,
			"name":          tagName,
		},
	}
	tags, err := tag.Ctl.List(ctx, q, nil)
	if err != nil {
		return err
	}
	if len(tags) > 0 {
		return tag.Ctl.Update(ctx, &tag.Tag{
			Tag: model_tag.Tag{
				ID:       tags[0].ID,
				PullTime: time.Now(),
			},
		}, "PullTime")
	}

	tagID, err := tag.Ctl.Ensure(ctx, a.RepositoryID, a.Artifact.ID, tagName)
	if err != nil {
		return err
	}
	// update the pull time of tag for the first time cache
	if err := tag.Ctl.Update(ctx, &tag.Tag{
		Tag: model_tag.Tag{
			ID:       tagID,
			PullTime: time.Now(),
		},
	}, "PullTime"); err != nil {
		log.Warningf("failed to update pull time for tag %v: %v", tagName, err)
	}

	// Fetch artifact with labels for event
	artWithLabels, err := c.artifactCtl.GetByReference(ctx, art.Repository, art.Digest, &artifact.Option{WithLabel: true})
	if err != nil {
		log.Warningf("failed to get artifact with labels for event: %v", err)
		// fallback to 'a'
		artWithLabels = &artifact.Artifact{Artifact: a.Artifact}
	}

	// Fire event
	e := &metadata.CreateTagEventMetadata{
		Ctx:              ctx,
		Tag:              tagName,
		Labels:           artWithLabels.AbstractLabelNames(),
		AttachedArtifact: &artWithLabels.Artifact,
	}
	event.BuildAndPublish(ctx, e)

	return nil
}
"""

lines[start_line:end_line+1] = [new_func]

with open('src/controller/proxy/controller.go', 'w') as f:
    f.writelines(lines)
