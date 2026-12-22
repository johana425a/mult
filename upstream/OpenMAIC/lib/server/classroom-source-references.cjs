"use strict";
// An interactive page names a picture of the material by its id (img_N). Put the
// unchanged pixels there before the page is loaded: a failed request for a file
// called "img_3" can disable an otherwise working page.
exports.bindSourceImages = function bindSourceImages(scenes, images) {
  if (!images?.length) return scenes;
  const sourceById = new Map(images.map(image => [image.id, image.src]));
  return scenes.map(scene => {
    if (scene.content?.type !== 'interactive' || typeof scene.content.html !== 'string') return scene;
    const html = scene.content.html.replace(/<img\b[^>]*>/gi, tag => tag.replace(
      /\bsrc\s*=\s*(?:"(img_\d+)"|'(img_\d+)'|(img_\d+)(?=[\s/>]))/gi,
      (_attribute, doubleQuoted, singleQuoted, unquoted) => {
        const id = doubleQuoted || singleQuoted || unquoted;
        const src = sourceById.get(id);
        if (typeof src !== 'string' || !/^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=]+$/.test(src))
          throw Error('SOURCE_REFERENCE_IMAGE: interactive source image is unavailable: ' + id);
        return 'src="' + src + '"';
      }));
    return html === scene.content.html ? scene : {...scene, content: {...scene.content, html}};
  });
};
