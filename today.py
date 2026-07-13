import re
import requests
import os
import hashlib

# Fine-grained personal access token with All Repositories access:
# Account permissions: read:Followers, read:Starring, read:Watching
# Repository permissions: read:Commit statuses, read:Contents, read:Metadata, read:Pull Requests
HEADERS = {'authorization': 'token ' + os.environ['ACCESS_TOKEN']}
USER_NAME = os.environ['USER_NAME']  # 'preetsinghmakkar'
README_PATH = 'README.md'


def simple_request(func_name, query, variables):
    request = requests.post('https://api.github.com/graphql', json={'query': query, 'variables': variables}, headers=HEADERS)
    if request.status_code == 200:
        return request
    raise Exception(func_name, ' has failed with a', request.status_code, request.text)


def graph_repos_stars(count_type, owner_affiliation, cursor=None):
    query = '''
    query ($owner_affiliation: [RepositoryAffiliation], $login: String!, $cursor: String) {
        user(login: $login) {
            repositories(first: 100, after: $cursor, ownerAffiliations: $owner_affiliation) {
                totalCount
                edges {
                    node {
                        ... on Repository {
                            nameWithOwner
                            stargazers { totalCount }
                        }
                    }
                }
                pageInfo { endCursor hasNextPage }
            }
        }
    }'''
    variables = {'owner_affiliation': owner_affiliation, 'login': USER_NAME, 'cursor': cursor}
    request = simple_request(graph_repos_stars.__name__, query, variables)
    data = request.json()['data']['user']['repositories']
    if count_type == 'repos':
        return data['totalCount']
    elif count_type == 'stars':
        return sum(edge['node']['stargazers']['totalCount'] for edge in data['edges'])


def recursive_loc(owner, repo_name, addition_total=0, deletion_total=0, my_commits=0, cursor=None):
    query = '''
    query ($repo_name: String!, $owner: String!, $cursor: String) {
        repository(name: $repo_name, owner: $owner) {
            defaultBranchRef {
                target {
                    ... on Commit {
                        history(first: 100, after: $cursor) {
                            totalCount
                            edges {
                                node {
                                    ... on Commit { committedDate }
                                    author { user { id } }
                                    deletions
                                    additions
                                }
                            }
                            pageInfo { endCursor hasNextPage }
                        }
                    }
                }
            }
        }
    }'''
    variables = {'repo_name': repo_name, 'owner': owner, 'cursor': cursor}
    request = requests.post('https://api.github.com/graphql', json={'query': query, 'variables': variables}, headers=HEADERS)
    if request.status_code != 200:
        if request.status_code == 403:
            raise Exception('Too many requests in a short amount of time -- hit the anti-abuse limit!')
        raise Exception('recursive_loc() has failed with a', request.status_code, request.text)
    branch = request.json()['data']['repository']['defaultBranchRef']
    if branch is None:
        return 0, 0, 0
    history = branch['target']['history']
    for node in history['edges']:
        if node['node']['author']['user'] == OWNER_ID:
            my_commits += 1
            addition_total += node['node']['additions']
            deletion_total += node['node']['deletions']
    if not history['edges'] or not history['pageInfo']['hasNextPage']:
        return addition_total, deletion_total, my_commits
    return recursive_loc(owner, repo_name, addition_total, deletion_total, my_commits, history['pageInfo']['endCursor'])


def loc_query(owner_affiliation, cursor=None, edges=None):
    edges = edges or []
    query = '''
    query ($owner_affiliation: [RepositoryAffiliation], $login: String!, $cursor: String) {
        user(login: $login) {
            repositories(first: 60, after: $cursor, ownerAffiliations: $owner_affiliation) {
                edges {
                    node {
                        ... on Repository {
                            nameWithOwner
                            defaultBranchRef { target { ... on Commit { history { totalCount } } } }
                        }
                    }
                }
                pageInfo { endCursor hasNextPage }
            }
        }
    }'''
    variables = {'owner_affiliation': owner_affiliation, 'login': USER_NAME, 'cursor': cursor}
    request = simple_request(loc_query.__name__, query, variables)
    data = request.json()['data']['user']['repositories']
    edges = edges + data['edges']
    if data['pageInfo']['hasNextPage']:
        return loc_query(owner_affiliation, data['pageInfo']['endCursor'], edges)
    return tally_loc(edges)


def tally_loc(edges, loc_add=0, loc_del=0, commits=0):
    filename = 'cache/' + hashlib.sha256(USER_NAME.encode('utf-8')).hexdigest() + '.json'
    cache = {}
    if os.path.exists(filename):
        import json
        with open(filename) as f:
            cache = json.load(f)

    for edge in edges:
        name = edge['node']['nameWithOwner']
        branch = edge['node']['defaultBranchRef']
        total_commits = branch['target']['history']['totalCount'] if branch else 0
        cached = cache.get(name)
        if cached and cached['total_commits'] == total_commits:
            add, dele, my_commits = cached['add'], cached['del'], cached['my_commits']
        elif branch is None:
            add, dele, my_commits = 0, 0, 0
        else:
            owner, repo_name = name.split('/')
            add, dele, my_commits = recursive_loc(owner, repo_name)
        cache[name] = {'total_commits': total_commits, 'add': add, 'del': dele, 'my_commits': my_commits}
        loc_add += add
        loc_del += dele
        commits += my_commits

    import json
    os.makedirs('cache', exist_ok=True)
    with open(filename, 'w') as f:
        json.dump(cache, f)

    return loc_add, loc_del, commits


def follower_getter(username):
    query = '''
    query($login: String!){
        user(login: $login) { followers { totalCount } }
    }'''
    request = simple_request(follower_getter.__name__, query, {'login': username})
    return int(request.json()['data']['user']['followers']['totalCount'])


def user_getter(username):
    query = '''
    query($login: String!){
        user(login: $login) { id }
    }'''
    request = simple_request(user_getter.__name__, query, {'login': username})
    return {'id': request.json()['data']['user']['id']}


def update_readme(repo_data, contrib_data, star_data, commit_data, follower_data, loc_add, loc_del):
    loc_total = loc_add - loc_del
    block = (
        f"```text\n"
        f"Repos:          {repo_data:>6,}  (contributed: {contrib_data:,})\n"
        f"Stars earned:   {star_data:>6,}\n"
        f"Commits (mine): {commit_data:>6,}\n"
        f"Followers:      {follower_data:>6,}\n"
        f"Lines of code:  {loc_total:>6,}  (+{loc_add:,} / -{loc_del:,})\n"
        f"```"
    )
    with open(README_PATH, 'r') as f:
        content = f.read()
    new_content = re.sub(
        r'(<!--START_SECTION:stats-->)(.*?)(<!--END_SECTION:stats-->)',
        lambda m: f"{m.group(1)}\n{block}\n{m.group(3)}",
        content,
        flags=re.DOTALL,
    )
    with open(README_PATH, 'w') as f:
        f.write(new_content)


if __name__ == '__main__':
    user_data = user_getter(USER_NAME)
    OWNER_ID = user_data

    repo_data = graph_repos_stars('repos', ['OWNER'])
    contrib_data = graph_repos_stars('repos', ['OWNER', 'COLLABORATOR', 'ORGANIZATION_MEMBER'])
    star_data = graph_repos_stars('stars', ['OWNER'])
    follower_data = follower_getter(USER_NAME)
    loc_add, loc_del, commit_data = loc_query(['OWNER', 'COLLABORATOR', 'ORGANIZATION_MEMBER'])

    update_readme(repo_data, contrib_data, star_data, commit_data, follower_data, loc_add, loc_del)
    print('README stats section updated.')
